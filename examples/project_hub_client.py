#!/usr/bin/env python3
"""Minimal Project Hub API client (stdlib only).

    python examples/project_hub_client.py login      # browser-based device login, saves the token
    python examples/project_hub_client.py projects   # list projects using the saved token
    python examples/project_hub_client.py logout     # delete the saved token

The server URL comes from --url or PROJECT_HUB_URL (default http://localhost:9998/).
The token can also be passed via PROJECT_HUB_TOKEN instead of the saved file.
"""

import argparse
import json
import os
import socket
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

TOKEN_FILE = Path(os.getenv("XDG_CONFIG_HOME", Path.home() / ".config")) / "project-hub" / "token"


class ApiError(Exception):
    def __init__(self, status: int, body: dict):
        super().__init__(f"HTTP {status}: {body}")
        self.status = status
        self.body = body


def request(
    base_url: str,
    method: str,
    path: str,
    body=None,
    token: str | None = None,
    if_match: int | None = None,
):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base_url.rstrip("/") + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if if_match is not None:
        req.add_header("If-Match", f'"{if_match}"')
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read() or b"{}")
        except ValueError:
            payload = {}
        raise ApiError(e.code, payload) from None


def device_login(base_url: str) -> str:
    """Runs the device authorization flow and returns the access token."""
    client_name = f"project_hub_client.py on {socket.gethostname()}"
    start = request(base_url, "POST", "/api/auth/device/code", {"client_name": client_name})

    print(f"\nOpen this URL in your browser and approve the request:\n\n  {start['verification_uri_complete']}\n", flush=True)
    print(f"Confirm the code shown matches: {start['user_code']}\n", flush=True)
    try:
        webbrowser.open(start["verification_uri_complete"])
    except Exception:
        pass

    interval = start["interval"]
    deadline = time.time() + start["expires_in"]
    while time.time() < deadline:
        time.sleep(interval)
        try:
            return request(base_url, "POST", "/api/auth/device/token", {"device_code": start["device_code"]})["access_token"]
        except ApiError as e:
            error = e.body.get("error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval += 5
                continue
            if error == "access_denied":
                sys.exit("❌ Access denied in the browser.")
            if error == "expired_token":
                break
            raise
    sys.exit("❌ The code expired. Run login again.")


def save_token(token: str):
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token)


def load_token() -> str:
    token = os.getenv("PROJECT_HUB_TOKEN")
    if token:
        return token
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    sys.exit("Not logged in. Run: python examples/project_hub_client.py login")


def get_projects(base_url: str, token: str) -> list[dict]:
    return request(base_url, "GET", "/api/projects", token=token)


def create_project(base_url: str, token: str, name: str) -> dict:
    return request(base_url, "POST", "/api/projects", {"name": name}, token=token)


def add_task(base_url: str, token: str, project_id: str, column_id: str, content: str) -> dict:
    return request(
        base_url,
        "POST",
        f"/api/projects/{project_id}/columns/{column_id}/tasks",
        {"content": content},
        token=token,
    )


def move_task(
    base_url: str,
    token: str,
    project_id: str,
    task_id: int,
    column_id: str,
    before: int | None = None,
    revision: int | None = None,
) -> dict:
    return request(
        base_url,
        "POST",
        f"/api/projects/{project_id}/tasks/{task_id}/move",
        {"column": column_id, "before": before},
        token=token,
        if_match=revision,
    )


def update_task(
    base_url: str,
    token: str,
    project_id: str,
    task_id: int,
    patch: dict,
    revision: int | None = None,
) -> dict:
    return request(
        base_url,
        "PATCH",
        f"/api/projects/{project_id}/tasks/{task_id}",
        patch,
        token=token,
        if_match=revision,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default=os.getenv("PROJECT_HUB_URL", "http://localhost:9998/"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("login")
    sub.add_parser("logout")
    sub.add_parser("projects")

    p_create = sub.add_parser("create-project")
    p_create.add_argument("name")

    p_add = sub.add_parser("add-task")
    p_add.add_argument("project_id")
    p_add.add_argument("content")
    p_add.add_argument("--column", default="todo")

    p_move = sub.add_parser("move-task")
    p_move.add_argument("project_id")
    p_move.add_argument("task_id", type=int)
    p_move.add_argument("column")
    p_move.add_argument("--before", type=int, default=None)
    p_move.add_argument("--revision", type=int, default=None)

    p_update = sub.add_parser("update-task")
    p_update.add_argument("project_id")
    p_update.add_argument("task_id", type=int)
    p_update.add_argument("--content", default=None)
    p_update.add_argument("--description", default=None)
    p_update.add_argument("--revision", type=int, default=None)

    args = parser.parse_args()

    if args.command == "login":
        token = device_login(args.url)
        save_token(token)
        print(f"✅ Logged in. Token saved to {TOKEN_FILE}")
    elif args.command == "logout":
        TOKEN_FILE.unlink(missing_ok=True)
        print("Token removed locally. Revoke it on the server with: python -m server tokens revoke <id>")
    else:
        token = load_token()
        try:
            if args.command == "projects":
                for p in get_projects(args.url, token):
                    tasks = sum(len(c["tasks"]) for c in p["columns"])
                    print(f"- {p['name']} (id={p['id']}) [{p['status']}] ({tasks} tasks)")
            elif args.command == "create-project":
                p = create_project(args.url, token, args.name)
                print(f"Created project {p['name']} (id={p['id']})")
            elif args.command == "add-task":
                t = add_task(args.url, token, args.project_id, args.column, args.content)
                print(f"Created task {t['id']}: {t['content']}")
            elif args.command == "move-task":
                t = move_task(args.url, token, args.project_id, args.task_id, args.column, args.before, args.revision)
                print(f"Moved task {t['id']} to {args.column} (rev {t.get('revision')})")
            elif args.command == "update-task":
                patch = {k: v for k, v in {"content": args.content, "description": args.description}.items() if v is not None}
                t = update_task(args.url, token, args.project_id, args.task_id, patch, args.revision)
                print(f"Updated task {t['id']} (rev {t.get('revision')})")
        except ApiError as e:
            if e.status == 401:
                sys.exit("❌ Token invalid or revoked. Run login again.")
            if e.status == 409 and isinstance(e.body, dict) and e.body.get("code") == "revision_conflict":
                sys.exit(f"❌ Conflict: {e.body.get('detail')} (current value: {e.body.get('current')})")
            raise


if __name__ == "__main__":
    main()
