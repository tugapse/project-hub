"""Shadow synchronization engine and lifecycle manager."""

import asyncio
import logging
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import httpx

from ...entities.dto import Project
from ..database import DatabaseRegistry, ProjectsDatabase
from ..events import event_bus
from ..rules import now_iso
from .client import RemoteSyncClient
from .merge import (
    AutoMergeResult,
    MergeConflict,
    find_project_in_snapshot,
    find_task_in_project,
    merge_project_update,
    merge_task_move,
    merge_task_update,
)
from .models import OutboxOp, SyncConfig, SyncConflictRecord, SyncStateSnapshot, SyncStatus
from .store import SyncStore

logger = logging.getLogger("project_hub")

MUTATION_DEBOUNCE_SECONDS = 0.35
BACKOFF_STEPS = (5, 10, 20, 30, 60)


def _new_id(prefix: str = "op") -> str:
    return f"{prefix}-{int(time.time() * 1000)}-{secrets.token_hex(4)}"


def _entity_key(op: OutboxOp) -> Optional[Tuple[str, str, str]]:
    if op.operation.startswith("project.") and op.project_id:
        return ("project", op.project_id, op.project_id)
    if op.operation.startswith("task.") and op.project_id and op.target_id:
        return ("task", op.project_id, str(op.target_id))
    return None


def _preserve_conflicted_entities(
    remote_projects: List[Project],
    local_projects: List[Project],
    conflicts: List[SyncConflictRecord],
) -> List[Project]:
    """Applies remote state while keeping local versions of entities with open conflicts."""
    if not conflicts:
        return remote_projects

    result = [p.model_copy(deep=True) for p in remote_projects]
    local_by_id = {p.id: p for p in local_projects}

    project_conflicts = {c.project_id for c in conflicts if c.entity_kind == "project"}
    task_conflicts = {(c.project_id, str(c.target_id)) for c in conflicts if c.entity_kind == "task"}

    # Preserve locally modified projects that have an open project conflict.
    for idx, proj in enumerate(result):
        if proj.id in project_conflicts and proj.id in local_by_id:
            local_p = local_by_id[proj.id]
            proj.name = local_p.name
            proj.status = local_p.status

    # Preserve locally modified tasks that have an open task conflict.
    for pid, tid_str in task_conflicts:
        local_p = local_by_id.get(pid)
        remote_p = find_project_in_snapshot(result, pid)
        if local_p is None or remote_p is None:
            continue
        try:
            tid = int(tid_str)
        except ValueError:
            continue
        local_col_id, local_task_dict = find_task_in_project(local_p, tid)
        if local_task_dict is None:
            continue
        # Remove the remote copy of that task and re-insert local copy in its local column (if present).
        for col in remote_p.columns:
            col.tasks = [t for t in col.tasks if t.id != tid]
        remote_p.archivedTasks = [t for t in remote_p.archivedTasks if t.id != tid]
        from ...entities.dto import Task

        local_task = Task(**local_task_dict)
        if local_col_id is not None:
            target_col = next((c for c in remote_p.columns if c.id == local_col_id), None)
            if target_col is not None:
                target_col.tasks.append(local_task)
            elif remote_p.columns:
                remote_p.columns[0].tasks.append(local_task)
        else:
            remote_p.archivedTasks.append(local_task)

    return result


class SyncEngine:
    """Runs push/pull synchronization for a single user's ProjectsDatabase."""

    def __init__(
        self,
        user_id: str,
        database: ProjectsDatabase,
        store: SyncStore,
        client_factory: Optional[Callable[[SyncConfig], RemoteSyncClient]] = None,
    ):
        self.user_id = user_id
        self.database = database
        self.store = store
        self._client_factory = client_factory or (lambda cfg: RemoteSyncClient(cfg.remote_url, cfg.token))
        self._sync_lock = threading.Lock()
        self._status: SyncStatus = SyncStatus.DISABLED
        self._last_error: Optional[str] = None
        self._wake_callback: Optional[Callable[[], None]] = None
        self._refresh_initial_status()

    def _refresh_initial_status(self) -> None:
        cfg = self.store.load_config()
        if cfg is None or not cfg.enabled:
            self._status = SyncStatus.DISABLED
            return
        conflicts = self.store.list_conflicts()
        state = self.store.load_state()
        self._last_error = state.get("last_error")
        if conflicts:
            self._status = SyncStatus.CONFLICT
        else:
            self._status = SyncStatus.SYNCED

    def set_wake_callback(self, callback: Optional[Callable[[], None]]) -> None:
        self._wake_callback = callback

    def is_linked(self) -> bool:
        cfg = self.store.load_config()
        return cfg is not None and cfg.enabled

    def get_status(self) -> SyncStateSnapshot:
        cfg = self.store.load_config()
        if cfg is None or not cfg.enabled:
            return SyncStateSnapshot(linked=False, status=SyncStatus.DISABLED)
        state = self.store.load_state()
        pending = len(self.store.list_outbox())
        conflicts = len(self.store.list_conflicts())
        status = self._status
        if status == SyncStatus.DISABLED:
            status = SyncStatus.CONFLICT if conflicts else SyncStatus.SYNCED
        elif conflicts and status == SyncStatus.SYNCED:
            status = SyncStatus.CONFLICT
        return SyncStateSnapshot(
            linked=True,
            remote_url=cfg.remote_url,
            device_name=cfg.device_name,
            status=status,
            pending_count=pending,
            conflict_count=conflicts,
            last_synced_at=state.get("last_synced_at"),
            last_error=self._last_error,
        )

    def _notify_status(self) -> None:
        snap = self.get_status()
        event_bus.publish(self.user_id, "sync_status_changed", snap.model_dump(mode="json"))

    def enqueue_mutation(self, mutation_meta: Dict[str, Any]) -> Optional[OutboxOp]:
        if not self.is_linked():
            return None
        op = OutboxOp(
            op_id=_new_id("op"),
            timestamp=now_iso(),
            operation=mutation_meta["operation"],
            project_id=mutation_meta.get("project_id"),
            column_id=mutation_meta.get("column_id"),
            target_id=str(mutation_meta["target_id"]) if mutation_meta.get("target_id") is not None else None,
            payload=mutation_meta.get("payload") or {},
            base_revision=mutation_meta.get("base_revision"),
        )
        self.store.append_outbox(op)
        self._notify_status()
        if self._wake_callback is not None:
            self._wake_callback()
        return op

    def sync_once(self) -> SyncStateSnapshot:
        """Runs a full Push -> Pull cycle synchronously. Safe to call from any thread."""
        cfg = self.store.load_config()
        if cfg is None or not cfg.enabled:
            self._status = SyncStatus.DISABLED
            return self.get_status()

        with self._sync_lock:
            self._status = SyncStatus.SYNCING
            self._notify_status()
            client = self._client_factory(cfg)

            try:
                pushed_any = self._push_outbox_locked(client)
                self._pull_remote_locked(client, ignore_etag=pushed_any)
            except httpx.RequestError as e:
                logger.info("Shadow sync offline (%s): %s", cfg.remote_url, e)
                self._status = SyncStatus.OFFLINE
                self._last_error = f"Main server unreachable: {e}"
                self._persist_last_error(self._last_error)
                self._notify_status()
                return self.get_status()
            except PermissionError as e:
                logger.warning("Shadow sync auth error: %s", e)
                self._status = SyncStatus.ERROR
                self._last_error = str(e)
                self._persist_last_error(self._last_error)
                self._notify_status()
                return self.get_status()
            except Exception as e:
                logger.warning("Shadow sync error: %s", e)
                self._status = SyncStatus.ERROR
                self._last_error = str(e)
                self._persist_last_error(self._last_error)
                self._notify_status()
                return self.get_status()

            conflicts = self.store.list_conflicts()
            self._last_error = None
            self._persist_last_error(None)
            self._status = SyncStatus.CONFLICT if conflicts else SyncStatus.SYNCED
            self._notify_status()
            return self.get_status()

    def _persist_last_error(self, error: Optional[str]) -> None:
        state = self.store.load_state()
        state["last_error"] = error
        self.store.save_state(state)

    def _push_outbox_locked(self, client: RemoteSyncClient) -> bool:
        ops = self.store.list_outbox()
        if not ops:
            return False

        conflicts = self.store.list_conflicts()
        blocked: Set[Tuple[str, str, str]] = {
            (c.entity_kind, c.project_id, str(c.target_id)) for c in conflicts
        }
        pushed_any = False

        for op in ops:
            key = _entity_key(op)
            if key is not None and key in blocked:
                continue

            resp = client.replay_operation(op)
            if resp.status_code in (401, 403):
                raise PermissionError("Main server rejected sync token. Re-run `python -m server sync link`.")

            if 200 <= resp.status_code < 300:
                self.store.remove_outbox_op(op.op_id)
                pushed_any = True
                continue

            if resp.status_code == 409:
                handled = self._handle_409_locked(client, op, resp, blocked)
                if handled:
                    pushed_any = True
                continue

            if resp.status_code == 404:
                self._handle_404_locked(op, blocked)
                continue

            raise RuntimeError(f"Main server returned {resp.status_code} for {op.operation}: {resp.text[:200]}")

        return pushed_any

    def _handle_409_locked(
        self,
        client: RemoteSyncClient,
        op: OutboxOp,
        resp: httpx.Response,
        blocked: Set[Tuple[str, str, str]],
    ) -> bool:
        try:
            body = resp.json()
        except Exception:
            body = {}

        # Revision conflict -> try field-level 3-way auto-merge!
        if body.get("code") == "revision_conflict" and isinstance(body.get("current"), dict):
            server_entity = body["current"]
            outcome = self._attempt_merge(client, op, server_entity)
            if isinstance(outcome, AutoMergeResult):
                if not outcome.merged_payload:
                    self.store.remove_outbox_op(op.op_id)
                    return True
                retry_op = op.model_copy(
                    update={
                        "op_id": _new_id("op"),
                        "payload": outcome.merged_payload,
                        "base_revision": outcome.next_revision,
                    }
                )
                retry_resp = client.replay_operation(retry_op)
                if 200 <= retry_resp.status_code < 300:
                    self.store.remove_outbox_op(op.op_id)
                    return True
                # If another concurrent edit landed right in between, fall through to conflict.
                try:
                    retry_body = retry_resp.json()
                    if isinstance(retry_body.get("current"), dict):
                        server_entity = retry_body["current"]
                except Exception:
                    pass
                outcome = MergeConflict(
                    entity_kind="project" if op.operation.startswith("project.") else "task",
                    label=str(server_entity.get("content") or server_entity.get("name") or op.target_id or ""),
                    action=op.operation,
                    conflicting_fields=sorted(op.payload.keys()),
                    local_fields=dict(op.payload),
                    server_fields={k: server_entity.get(k) for k in op.payload.keys()},
                    server_entity=server_entity,
                )

            self._record_conflict(op, outcome, blocked)
            return False

        # Duplicate ID on create (e.g. two offline devices created an entity in the same ms) -> already exists or remap.
        if op.operation == "project.create" and op.project_id:
            new_pid = f"{int(time.time() * 1000)}{secrets.randbelow(900) + 100}"
            self._remap_project_id_in_outbox(op.project_id, new_pid)
            return False
        if op.operation == "task.create" and op.project_id and op.target_id:
            new_tid = int(time.time() * 1000) + secrets.randbelow(10000) + 1
            self._remap_task_id_in_outbox(op.project_id, op.target_id, new_tid)
            return False
        if op.operation == "column.create":
            # Column with same id already exists on Main -> treat as applied.
            self.store.remove_outbox_op(op.op_id)
            return True

        raise RuntimeError(f"Unhandled 409 for {op.operation}: {resp.text[:200]}")

    def _attempt_merge(
        self,
        client: RemoteSyncClient,
        op: OutboxOp,
        server_entity: Dict[str, Any],
    ) -> AutoMergeResult | MergeConflict:
        base_projects = self.store.load_base_snapshot()
        base_project = find_project_in_snapshot(base_projects, op.project_id) if op.project_id else None

        if op.operation == "task.update" and op.target_id is not None:
            base_task = None
            if base_project is not None:
                try:
                    _, base_task = find_task_in_project(base_project, int(op.target_id))
                except ValueError:
                    base_task = None
            return merge_task_update(op, base_task, server_entity)

        if op.operation == "project.update":
            return merge_project_update(op, base_project, server_entity)

        if op.operation == "task.move" and op.project_id and op.target_id is not None:
            base_col_id = None
            if base_project is not None:
                try:
                    base_col_id, _ = find_task_in_project(base_project, int(op.target_id))
                except ValueError:
                    base_col_id = None
            server_col_id = None
            remote_proj = client.fetch_project(op.project_id)
            if remote_proj is not None:
                try:
                    server_col_id, _ = find_task_in_project(remote_proj, int(op.target_id))
                except ValueError:
                    server_col_id = None
            return merge_task_move(op, base_col_id, server_col_id, server_entity)

        # Deletes / project.move on stale revision -> surface conflict so user decides.
        entity_kind = "project" if op.operation.startswith("project.") else "task"
        label = str(server_entity.get("content") or server_entity.get("name") or op.target_id or "")
        return MergeConflict(
            entity_kind=entity_kind,
            label=label,
            action=op.operation.replace(".", " "),
            conflicting_fields=sorted(op.payload.keys()) or ["revision"],
            local_fields=dict(op.payload) or {"action": op.operation},
            server_fields={"revision": server_entity.get("revision"), "summary": label},
            server_entity=server_entity,
        )

    def _handle_404_locked(self, op: OutboxOp, blocked: Set[Tuple[str, str, str]]) -> None:
        if op.operation.endswith(".delete"):
            # Already deleted on Main -> no-op.
            self.store.remove_outbox_op(op.op_id)
            return
        entity_kind = "project" if op.operation.startswith("project.") else "task"
        conflict = MergeConflict(
            entity_kind=entity_kind,
            label=str(op.payload.get("content") or op.payload.get("name") or op.target_id or op.project_id or "Item"),
            action=op.operation.replace(".", " "),
            conflicting_fields=["deleted"],
            local_fields=dict(op.payload) or {"action": op.operation},
            server_fields={"status": "Deleted on Main server"},
            server_entity=None,
            deleted_on_server=True,
        )
        self._record_conflict(op, conflict, blocked)

    def _record_conflict(
        self,
        op: OutboxOp,
        conflict: MergeConflict,
        blocked: Set[Tuple[str, str, str]],
    ) -> None:
        pid = op.project_id or ""
        tid = str(op.target_id or pid)
        record = SyncConflictRecord(
            conflict_id=_new_id("cf"),
            op_id=op.op_id,
            entity_kind=conflict.entity_kind,
            project_id=pid,
            target_id=tid,
            label=conflict.label,
            action=conflict.action,
            conflicting_fields=conflict.conflicting_fields,
            local_fields=conflict.local_fields,
            server_fields=conflict.server_fields,
            server_entity=conflict.server_entity,
            deleted_on_server=conflict.deleted_on_server,
            created_at=now_iso(),
        )
        self.store.add_conflict(record)
        blocked.add((record.entity_kind, record.project_id, record.target_id))

    def _remap_project_id_in_outbox(self, old_pid: str, new_pid: str) -> None:
        ops = self.store.list_outbox()
        for op in ops:
            if op.project_id == old_pid:
                op.project_id = new_pid
            if op.target_id == old_pid:
                op.target_id = new_pid
            if op.operation == "project.create" and op.payload.get("id") == old_pid:
                op.payload["id"] = new_pid
        self.store.replace_outbox(ops)

    def _remap_task_id_in_outbox(self, project_id: str, old_tid: str, new_tid: int) -> None:
        ops = self.store.list_outbox()
        for op in ops:
            if op.project_id == project_id and op.target_id == old_tid:
                op.target_id = str(new_tid)
            if op.operation == "task.create" and op.project_id == project_id and str(op.payload.get("id")) == old_tid:
                op.payload["id"] = new_tid
        self.store.replace_outbox(ops)

    def _pull_remote_locked(self, client: RemoteSyncClient, *, ignore_etag: bool = False) -> None:
        state = self.store.load_state()
        etag = None if ignore_etag else state.get("last_remote_etag")
        remote_projects, new_etag = client.fetch_projects(etag=etag)

        outbox = self.store.list_outbox()
        has_pending_settings = any(op.operation == "settings.update" for op in outbox)
        remote_settings = None if has_pending_settings else client.fetch_settings()

        if remote_projects is not None:
            self.store.save_base_snapshot(remote_projects)
            conflicts = self.store.list_conflicts()
            merged_local = _preserve_conflicted_entities(
                remote_projects,
                self.database.get_projects(),
                conflicts,
            )
            self.database.apply_remote_state(merged_local, settings=remote_settings)
        elif remote_settings is not None:
            self.database.apply_remote_state(None, settings=remote_settings)

        state["last_synced_at"] = now_iso()
        if new_etag:
            state["last_remote_etag"] = new_etag
        self.store.save_state(state)

    def resolve_conflict(self, conflict_id: str, resolution: str) -> SyncStateSnapshot:
        """Resolves a pending conflict with `'keep_server'` or `'keep_local'` and triggers sync."""
        record = self.store.pop_conflict(conflict_id)
        if record is None:
            raise KeyError(f"Conflict not found: {conflict_id}")

        if resolution == "keep_server":
            # Drop the conflicted op and any subsequent outbox ops for the same entity.
            remaining = [
                op
                for op in self.store.list_outbox()
                if not (
                    op.op_id == record.op_id
                    or _entity_key(op) == (record.entity_kind, record.project_id, record.target_id)
                )
            ]
            self.store.replace_outbox(remaining)
            # Clear cached etag so the next pull restores the server's version cleanly.
            state = self.store.load_state()
            state.pop("last_remote_etag", None)
            self.store.save_state(state)
        elif resolution == "keep_local":
            ops = self.store.list_outbox()
            updated_ops: List[OutboxOp] = []
            for op in ops:
                if op.op_id == record.op_id:
                    if record.deleted_on_server:
                        # Cannot patch/move a deleted entity -> drop stale op (user can recreate if needed).
                        continue
                    op = op.model_copy(update={"op_id": _new_id("op"), "force": True, "base_revision": None})
                updated_ops.append(op)
            self.store.replace_outbox(updated_ops)
        else:
            raise ValueError(f"Invalid resolution: {resolution}")

        return self.sync_once()


class SyncManager:
    """Manages per-user SyncEngines and their background SSE/polling loops."""

    def __init__(self, databases: DatabaseRegistry):
        self.databases = databases
        self._lock = threading.Lock()
        self._engines: Dict[str, SyncEngine] = {}
        self._tasks: Dict[str, asyncio.Task] = {}
        self._wake_events: Dict[str, asyncio.Event] = {}
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False

    def get_engine(self, user_id: str) -> SyncEngine:
        with self._lock:
            engine = self._engines.get(user_id)
            if engine is None:
                db = self.databases.get(user_id)
                store = SyncStore(self.databases.user_dir(user_id) / "sync")
                engine = SyncEngine(user_id, db, store)
                engine.set_wake_callback(lambda uid=user_id: self.request_sync(uid))
                self._engines[user_id] = engine
            return engine

    def record_mutation(self, user_id: str, mutation_meta: Dict[str, Any]) -> None:
        engine = self.get_engine(user_id)
        if engine.is_linked():
            engine.enqueue_mutation(mutation_meta)

    def is_offline_shadow(self, user_id: str) -> bool:
        engine = self.get_engine(user_id)
        if not engine.is_linked():
            return False
        snap = engine.get_status()
        return snap.status == SyncStatus.OFFLINE

    def is_linked(self, user_id: str) -> bool:
        return self.get_engine(user_id).is_linked()

    def request_sync(self, user_id: str) -> None:
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        event = self._wake_events.get(user_id)
        if event is not None:
            loop.call_soon_threadsafe(event.set)

    async def start(self) -> None:
        self._loop = asyncio.get_running_loop()
        self._running = True
        users_dir = self.databases.users_dir
        if not users_dir.is_dir():
            return
        for entry in users_dir.iterdir():
            if not entry.is_dir() or not entry.name.isalnum():
                continue
            if (entry / "sync" / "config.json").exists():
                self._ensure_worker_started(entry.name)

    def _ensure_worker_started(self, user_id: str) -> None:
        if not self._running or self._loop is None or user_id in self._tasks:
            return
        engine = self.get_engine(user_id)
        if not engine.is_linked():
            return
        wake = asyncio.Event()
        self._wake_events[user_id] = wake
        self._tasks[user_id] = asyncio.create_task(self._user_sync_loop(user_id, engine, wake))

    async def stop(self) -> None:
        self._running = False
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._tasks.clear()
        self._wake_events.clear()
        self._loop = None

    async def _user_sync_loop(self, user_id: str, engine: SyncEngine, wake: asyncio.Event) -> None:
        """Background sync loop: initial sync + SSE listener + periodic poll fallback."""
        backoff_idx = 0
        # Initial sync on startup.
        await asyncio.to_thread(engine.sync_once)

        sse_task: Optional[asyncio.Task] = None
        try:
            while self._running and engine.is_linked():
                cfg = engine.store.load_config()
                if cfg is None or not cfg.enabled:
                    break

                if sse_task is None or sse_task.done():
                    sse_task = asyncio.create_task(self._sse_listener(cfg, wake))

                snap = engine.get_status()
                wait_seconds = (
                    BACKOFF_STEPS[min(backoff_idx, len(BACKOFF_STEPS) - 1)]
                    if snap.status == SyncStatus.OFFLINE
                    else cfg.poll_interval_seconds
                )

                try:
                    await asyncio.wait_for(wake.wait(), timeout=wait_seconds)
                    wake.clear()
                    # Short debounce to coalesce rapid consecutive local edits.
                    await asyncio.sleep(MUTATION_DEBOUNCE_SECONDS)
                    wake.clear()
                except asyncio.TimeoutError:
                    pass

                result = await asyncio.to_thread(engine.sync_once)
                if result.status == SyncStatus.OFFLINE:
                    backoff_idx = min(backoff_idx + 1, len(BACKOFF_STEPS) - 1)
                else:
                    backoff_idx = 0
        except asyncio.CancelledError:
            pass
        finally:
            if sse_task is not None and not sse_task.done():
                sse_task.cancel()
                await asyncio.gather(sse_task, return_exceptions=True)

    async def _sse_listener(self, cfg: SyncConfig, wake: asyncio.Event) -> None:
        client = RemoteSyncClient(cfg.remote_url, cfg.token)
        try:
            async for event_name in client.stream_events():
                if event_name == "projects_changed":
                    wake.set()
        except asyncio.CancelledError:
            raise
        except Exception:
            # Main is offline or restarted; outer loop handles backoff & reconnect.
            await asyncio.sleep(BACKOFF_STEPS[0])
