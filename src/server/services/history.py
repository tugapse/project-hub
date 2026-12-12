import json
import logging
import os
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from ..entities.dto import Column, Project, ProjectStatus, Task
from .mutations import NotFoundError, find_column, find_project, find_task
from .rules import DONE_COLUMN_ID, now_iso
from .storage import write_json_atomic

logger = logging.getLogger("project_hub")

DEFAULT_OP_RETENTION_DAYS = int(os.getenv("PROJECT_HUB_HISTORY_OP_DAYS", "30"))
DEFAULT_SNAPSHOT_RETENTION_DAYS = int(os.getenv("PROJECT_HUB_HISTORY_SNAPSHOT_DAYS", "90"))


class HistoryAuthor(BaseModel):
    username: str
    kind: str = "system"  # "session" | "api" | "system"
    label: str = "System"


class HistoryEntry(BaseModel):
    id: str
    timestamp: str
    author: HistoryAuthor
    operation: str
    summary: str
    project_id: Optional[str] = None
    project_name: Optional[str] = None
    target_id: Optional[str] = None
    previous_state: Dict[str, Any]
    undone: bool = False


class SnapshotSummary(BaseModel):
    id: str
    date: str
    timestamp: str
    project_count: int
    task_count: int


class HistoryListResponse(BaseModel):
    operations: List[HistoryEntry]
    snapshots: List[SnapshotSummary]


class HistoryRestoreResponse(BaseModel):
    status: str = "ok"
    entry: HistoryEntry
    projects: List[Project]


def author_from_principal(principal) -> HistoryAuthor:
    if principal is None:
        return HistoryAuthor(username="system", kind="system", label="System")
    raw_kind = getattr(principal.token, "kind", "session")
    kind = raw_kind if isinstance(raw_kind, str) else "session"
    raw_name = getattr(principal.token, "name", "")
    token_name = raw_name if isinstance(raw_name, str) else ""
    raw_user = getattr(principal.user, "username", "unknown")
    username = raw_user if isinstance(raw_user, str) else "unknown"
    label = f"{username} (web)" if kind == "session" else (token_name or f"{username} (API)")
    return HistoryAuthor(username=username, kind=kind, label=label)


def _parse_iso(ts: str) -> Optional[datetime]:
    try:
        if ts.endswith("Z"):
            ts = ts[:-1] + "+00:00"
        dt = datetime.fromisoformat(ts)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    except ValueError:
        return None


def _count_tasks(projects_data: List[dict]) -> int:
    total = 0
    for p in projects_data:
        for c in p.get("columns", []):
            total += len(c.get("tasks", []))
        total += len(p.get("archivedTasks", []))
    return total


class HistoryStore:
    """Per-user append-only operation log and daily snapshots under `<user_dir>/history/`."""

    def __init__(
        self,
        directory: Path,
        op_retention_days: int = DEFAULT_OP_RETENTION_DAYS,
        snapshot_retention_days: int = DEFAULT_SNAPSHOT_RETENTION_DAYS,
    ):
        self.directory = directory
        self.ops_file = directory / "operations.jsonl"
        self.snapshots_dir = directory / "snapshots"
        self.op_retention_days = op_retention_days
        self.snapshot_retention_days = snapshot_retention_days
        self._lock = threading.Lock()

    def record(
        self,
        *,
        author: HistoryAuthor,
        operation: str,
        summary: str,
        previous_state: Dict[str, Any],
        current_projects: List[Project],
        project_id: Optional[str] = None,
        project_name: Optional[str] = None,
        target_id: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> HistoryEntry:
        dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        entry = HistoryEntry(
            id=f"{int(dt.timestamp() * 1000)}-{secrets.token_hex(3)}",
            timestamp=now_iso(dt),
            author=author,
            operation=operation,
            summary=summary,
            project_id=project_id,
            project_name=project_name,
            target_id=target_id,
            previous_state=previous_state,
            undone=False,
        )
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with open(self.ops_file, "a", encoding="utf-8") as f:
                f.write(entry.model_dump_json() + "\n")
                f.flush()
            self._ensure_daily_snapshot_locked(current_projects, dt)
        return entry

    def _ensure_daily_snapshot_locked(self, projects: List[Project], now: datetime) -> None:
        day = now.strftime("%Y-%m-%d")
        snap_path = self.snapshots_dir / f"{day}.json"
        if snap_path.exists():
            return
        self.snapshots_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "id": day,
            "date": day,
            "timestamp": now_iso(now),
            "projects": [p.model_dump(mode="json") for p in projects],
        }
        write_json_atomic(snap_path, payload)
        self._prune_locked(now)

    def create_snapshot(self, projects: List[Project], now: Optional[datetime] = None) -> SnapshotSummary:
        dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        day = dt.strftime("%Y-%m-%d")
        projects_data = [p.model_dump(mode="json") for p in projects]
        payload = {
            "id": day,
            "date": day,
            "timestamp": now_iso(dt),
            "projects": projects_data,
        }
        with self._lock:
            self.snapshots_dir.mkdir(parents=True, exist_ok=True)
            write_json_atomic(self.snapshots_dir / f"{day}.json", payload)
            self._prune_locked(dt)
        return SnapshotSummary(
            id=day,
            date=day,
            timestamp=payload["timestamp"],
            project_count=len(projects_data),
            task_count=_count_tasks(projects_data),
        )

    def prune(self, now: Optional[datetime] = None) -> None:
        dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
        with self._lock:
            self._prune_locked(dt)

    def _prune_locked(self, now: datetime) -> None:
        if self.op_retention_days > 0 and self.ops_file.exists():
            cutoff = now - timedelta(days=self.op_retention_days)
            kept: List[str] = []
            for entry in self._read_ops_locked():
                ts = _parse_iso(entry.timestamp)
                if ts is None or ts >= cutoff:
                    kept.append(entry.model_dump_json())
            tmp = self.ops_file.with_suffix(".jsonl.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for line in kept:
                    f.write(line + "\n")
                f.flush()
            os.replace(tmp, self.ops_file)

        if self.snapshot_retention_days > 0 and self.snapshots_dir.is_dir():
            snap_cutoff = (now - timedelta(days=self.snapshot_retention_days)).strftime("%Y-%m-%d")
            for path in self.snapshots_dir.glob("*.json"):
                if path.stem < snap_cutoff:
                    path.unlink(missing_ok=True)

    def list_operations(self, limit: int = 50, project_id: Optional[str] = None) -> List[HistoryEntry]:
        with self._lock:
            entries = self._read_ops_locked()
        if project_id:
            entries = [e for e in entries if e.project_id == project_id]
        entries.reverse()
        return entries[:limit]

    def get_operation(self, op_id: str) -> Optional[HistoryEntry]:
        with self._lock:
            for entry in self._read_ops_locked():
                if entry.id == op_id:
                    return entry
        return None

    def mark_undone(self, op_id: str) -> None:
        with self._lock:
            entries = self._read_ops_locked()
            changed = False
            for entry in entries:
                if entry.id == op_id and not entry.undone:
                    entry.undone = True
                    changed = True
            if changed:
                tmp = self.ops_file.with_suffix(".jsonl.tmp")
                with open(tmp, "w", encoding="utf-8") as f:
                    for entry in entries:
                        f.write(entry.model_dump_json() + "\n")
                    f.flush()
                os.replace(tmp, self.ops_file)

    def list_snapshots(self) -> List[SnapshotSummary]:
        with self._lock:
            if not self.snapshots_dir.is_dir():
                return []
            summaries: List[SnapshotSummary] = []
            for path in sorted(self.snapshots_dir.glob("*.json"), reverse=True):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    projs = data.get("projects", [])
                    summaries.append(
                        SnapshotSummary(
                            id=data.get("id", path.stem),
                            date=data.get("date", path.stem),
                            timestamp=data.get("timestamp", ""),
                            project_count=len(projs),
                            task_count=_count_tasks(projs),
                        )
                    )
                except Exception as e:
                    logger.warning("Failed to read snapshot %s: %s", path, e)
            return summaries

    def load_snapshot(self, snapshot_id: str) -> List[Project]:
        if not snapshot_id or "/" in snapshot_id or "\\" in snapshot_id or ".." in snapshot_id:
            raise NotFoundError(f"Snapshot not found: {snapshot_id}")
        path = self.snapshots_dir / f"{snapshot_id}.json"
        if not path.exists():
            raise NotFoundError(f"Snapshot not found: {snapshot_id}")
        data = json.loads(path.read_text(encoding="utf-8"))
        return [Project(**p) for p in data.get("projects", [])]

    def _read_ops_locked(self) -> List[HistoryEntry]:
        if not self.ops_file.exists():
            return []
        entries: List[HistoryEntry] = []
        with open(self.ops_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entries.append(HistoryEntry.model_validate_json(line))
                except Exception as e:
                    logger.warning("Skipping corrupt history entry: %s", e)
        return entries


def apply_undo(projects: List[Project], entry: HistoryEntry) -> None:
    """Reverts `entry` in place on `projects`."""
    op = entry.operation
    prev = entry.previous_state

    if op == "project.create":
        pid = prev["project_id"]
        idx = next((i for i, p in enumerate(projects) if p.id == pid), None)
        if idx is not None:
            projects.pop(idx)
        return

    if op == "project.update":
        project = find_project(projects, prev["project_id"])
        for k, v in prev.get("fields", {}).items():
            if k == "status":
                project.status = ProjectStatus(v)
            else:
                setattr(project, k, v)
        return

    if op == "project.delete":
        restored = Project(**prev["project"])
        if any(p.id == restored.id for p in projects):
            return
        idx = min(max(0, prev.get("index", len(projects))), len(projects))
        projects.insert(idx, restored)
        return

    if op == "project.move":
        pid = prev["project_id"]
        cur_idx = next((i for i, p in enumerate(projects) if p.id == pid), None)
        if cur_idx is None:
            raise NotFoundError(f"Project not found: {pid}")
        project = projects.pop(cur_idx)
        if "status" in prev:
            project.status = ProjectStatus(prev["status"])
        idx = min(max(0, prev.get("index", len(projects))), len(projects))
        projects.insert(idx, project)
        return

    if op == "column.create":
        project = find_project(projects, prev["project_id"])
        cid = prev["column_id"]
        project.columns = [c for c in project.columns if c.id != cid]
        return

    if op == "column.update":
        project = find_project(projects, prev["project_id"])
        col = find_column(project, prev["column_id"])
        col.title = prev["title"]
        return

    if op == "column.delete":
        project = find_project(projects, prev["project_id"])
        col = Column(**prev["column"])
        idx = min(max(0, prev.get("index", len(project.columns))), len(project.columns))
        project.columns.insert(idx, col)
        return

    if op == "column.move":
        project = find_project(projects, prev["project_id"])
        cid = prev["column_id"]
        cur_idx = next((i for i, c in enumerate(project.columns) if c.id == cid), None)
        if cur_idx is None:
            raise NotFoundError(f"Column not found: {cid}")
        col = project.columns.pop(cur_idx)
        idx = min(max(0, prev.get("index", len(project.columns))), len(project.columns))
        project.columns.insert(idx, col)
        return

    if op == "task.create":
        project = find_project(projects, prev["project_id"])
        tid = prev["task_id"]
        try:
            col, idx, _ = find_task(project, tid)
            if col is not None:
                col.tasks.pop(idx)
            else:
                project.archivedTasks.pop(idx)
        except NotFoundError:
            pass
        if "project_status" in prev:
            project.status = ProjectStatus(prev["project_status"])
        return

    if op == "task.update":
        project = find_project(projects, prev["project_id"])
        _, _, task = find_task(project, prev["task_id"])
        for k, v in prev.get("fields", {}).items():
            setattr(task, k, v)
        return

    if op == "task.delete":
        project = find_project(projects, prev["project_id"])
        task = Task(**prev["task"])
        cid = prev.get("column_id")
        if cid is not None:
            col = find_column(project, cid)
            idx = min(max(0, prev.get("index", len(col.tasks))), len(col.tasks))
            col.tasks.insert(idx, task)
        else:
            idx = min(max(0, prev.get("index", len(project.archivedTasks))), len(project.archivedTasks))
            project.archivedTasks.insert(idx, task)
        return

    if op == "task.move":
        project = find_project(projects, prev["project_id"])
        cur_col, cur_idx, _ = find_task(project, prev["task_id"])
        task = cur_col.tasks.pop(cur_idx) if cur_col is not None else project.archivedTasks.pop(cur_idx)
        task.completedAt = prev.get("completedAt")
        old_cid = prev.get("column_id")
        if old_cid is not None:
            old_col = find_column(project, old_cid)
            idx = min(max(0, prev.get("index", len(old_col.tasks))), len(old_col.tasks))
            old_col.tasks.insert(idx, task)
        else:
            idx = min(max(0, prev.get("index", len(project.archivedTasks))), len(project.archivedTasks))
            project.archivedTasks.insert(idx, task)
        if "project_status" in prev:
            project.status = ProjectStatus(prev["project_status"])
        return

    if op == "task.archive":
        project = find_project(projects, prev["project_id"])
        done = find_column(project, DONE_COLUMN_ID)
        restored_ids = set()
        for item in prev.get("tasks", []):
            task = Task(**item["task"])
            restored_ids.add(task.id)
            idx = min(max(0, item.get("index", len(done.tasks))), len(done.tasks))
            done.tasks.insert(idx, task)
        project.archivedTasks = [t for t in project.archivedTasks if t.id not in restored_ids]
        return

    if op == "task.restore":
        project = find_project(projects, prev["project_id"])
        col, cur_idx, _ = find_task(project, prev["task_id"])
        task = col.tasks.pop(cur_idx) if col is not None else project.archivedTasks.pop(cur_idx)
        task.completedAt = prev.get("completedAt")
        idx = min(max(0, prev.get("archived_index", 0)), len(project.archivedTasks))
        project.archivedTasks.insert(idx, task)
        return

    if op in ("bulk.replace", "history.restore", "history.undo"):
        projects[:] = [Project(**p) for p in prev.get("projects", [])]
        return

    raise ValueError(f"Unsupported undo operation: {op}")
