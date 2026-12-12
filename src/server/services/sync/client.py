"""HTTP and SSE client used by the Shadow instance to talk to the Main server."""

import json
import logging
import time
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

import httpx

from ...entities.dto import Project, UserSettings
from .models import OutboxOp

logger = logging.getLogger("project_hub")

DEFAULT_TIMEOUT = 15.0


def normalize_remote_url(url: str) -> str:
    return url.strip().rstrip("/")


class RemoteSyncClient:
    """Thin httpx wrapper around the Main server's granular REST and SSE API."""

    def __init__(
        self,
        remote_url: str,
        token: str,
        timeout: float = DEFAULT_TIMEOUT,
        transport: Optional[httpx.BaseTransport] = None,
    ):
        self.remote_url = normalize_remote_url(remote_url)
        self.token = token
        self.timeout = timeout
        self._transport = transport

    def _headers(
        self,
        *,
        if_match: Optional[int] = None,
        if_none_match: Optional[str] = None,
        idempotency_key: Optional[str] = None,
    ) -> Dict[str, str]:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "application/json",
        }
        if if_match is not None:
            headers["If-Match"] = f'"{if_match}"'
        if if_none_match:
            headers["If-None-Match"] = if_none_match
        if idempotency_key:
            headers["X-Idempotency-Key"] = idempotency_key
        return headers

    def _client(self) -> httpx.Client:
        kwargs: Dict[str, Any] = {"base_url": self.remote_url, "timeout": self.timeout}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def check_health(self) -> bool:
        try:
            with self._client() as client:
                resp = client.get("/api/health")
                return resp.status_code == 200
        except httpx.HTTPError:
            return False

    def fetch_projects(self, etag: Optional[str] = None) -> Tuple[Optional[List[Project]], Optional[str]]:
        """Returns `(projects, new_etag)` or `(None, etag)` on 304 Not Modified."""
        with self._client() as client:
            resp = client.get("/api/projects", headers=self._headers(if_none_match=etag))
            if resp.status_code == 304:
                return None, resp.headers.get("ETag") or etag
            resp.raise_for_status()
            data = resp.json()
            projects = [Project(**p) for p in data]
            return projects, resp.headers.get("ETag")

    def fetch_project(self, project_id: str) -> Optional[Project]:
        with self._client() as client:
            resp = client.get(f"/api/projects/{project_id}", headers=self._headers())
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return Project(**resp.json())

    def fetch_settings(self) -> Optional[UserSettings]:
        with self._client() as client:
            resp = client.get("/api/settings", headers=self._headers())
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return UserSettings(**resp.json())

    def replay_operation(self, op: OutboxOp) -> httpx.Response:
        """Executes a queued `OutboxOp` against the Main server."""
        if_match = None if op.force else op.base_revision
        headers = self._headers(if_match=if_match, idempotency_key=op.op_id)
        name = op.operation
        pid = op.project_id
        cid = op.column_id
        tid = op.target_id
        payload = op.payload

        with self._client() as client:
            if name == "project.create":
                return client.post("/api/projects", json=payload, headers=headers)
            if name == "project.update":
                return client.patch(f"/api/projects/{pid}", json=payload, headers=headers)
            if name == "project.delete":
                return client.delete(f"/api/projects/{pid}", headers=headers)
            if name == "project.move":
                return client.post(f"/api/projects/{pid}/move", json=payload, headers=headers)
            if name == "column.create":
                return client.post(f"/api/projects/{pid}/columns", json=payload, headers=headers)
            if name == "column.update":
                return client.patch(f"/api/projects/{pid}/columns/{cid}", json=payload, headers=headers)
            if name == "column.delete":
                return client.delete(f"/api/projects/{pid}/columns/{cid}", headers=headers)
            if name == "column.move":
                return client.post(f"/api/projects/{pid}/columns/{cid}/move", json=payload, headers=headers)
            if name == "task.create":
                return client.post(f"/api/projects/{pid}/columns/{cid}/tasks", json=payload, headers=headers)
            if name == "task.update":
                return client.patch(f"/api/projects/{pid}/tasks/{tid}", json=payload, headers=headers)
            if name == "task.delete":
                return client.delete(f"/api/projects/{pid}/tasks/{tid}", headers=headers)
            if name == "task.move":
                return client.post(f"/api/projects/{pid}/tasks/{tid}/move", json=payload, headers=headers)
            if name == "task.archive":
                return client.post(f"/api/projects/{pid}/tasks/archive", json=payload, headers=headers)
            if name == "task.restore":
                return client.post(f"/api/projects/{pid}/tasks/{tid}/restore", json=payload, headers=headers)
            if name == "settings.update":
                return client.put("/api/settings", json=payload, headers=headers)
            raise ValueError(f"Unsupported sync operation: {name}")

    async def stream_events(self) -> AsyncIterator[str]:
        """Connects to the Main server's SSE stream and yields event names."""
        timeout = httpx.Timeout(connect=10.0, read=60.0, write=10.0, pool=10.0)
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Accept": "text/event-stream",
        }
        async with httpx.AsyncClient(base_url=self.remote_url, timeout=timeout) as client:
            async with client.stream("GET", "/api/events", headers=headers) as resp:
                resp.raise_for_status()
                event_name = "message"
                async for line in resp.aiter_lines():
                    if not line:
                        continue
                    if line.startswith(":"):
                        continue
                    if line.startswith("event:"):
                        event_name = line[len("event:") :].strip()
                    elif line.startswith("data:"):
                        yield event_name
                        event_name = "message"


# --- Device Flow helpers for `python -m server sync link` ---

def start_device_flow(remote_url: str, client_name: str, timeout: float = DEFAULT_TIMEOUT) -> Dict[str, Any]:
    base = normalize_remote_url(remote_url)
    with httpx.Client(base_url=base, timeout=timeout) as client:
        resp = client.post("/api/auth/device/code", json={"client_name": client_name})
        resp.raise_for_status()
        return resp.json()


def poll_device_token(
    remote_url: str,
    device_code: str,
    interval: int = 3,
    expires_in: int = 300,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:
    base = normalize_remote_url(remote_url)
    deadline = time.time() + expires_in
    with httpx.Client(base_url=base, timeout=timeout) as client:
        while time.time() < deadline:
            resp = client.post("/api/auth/device/token", json={"device_code": device_code})
            if resp.status_code == 200:
                return resp.json()["access_token"]
            try:
                err = resp.json().get("error")
            except Exception:
                err = resp.text
            if err == "authorization_pending":
                time.sleep(max(1, interval))
                continue
            if err == "access_denied":
                raise RuntimeError("Authorization was denied on the Main server.")
            if err == "expired_token":
                raise RuntimeError("Device code expired before approval.")
            raise RuntimeError(f"Device authorization failed ({resp.status_code}): {err}")
    raise RuntimeError("Timed out waiting for device approval.")
