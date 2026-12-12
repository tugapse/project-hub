import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Tuple, TypeVar

from ..entities.dto import (
    Column,
    ColumnCreate,
    ColumnPatch,
    Project,
    ProjectCreate,
    ProjectPatch,
    ProjectStatus,
    Task,
    TaskCreate,
    TaskPatch,
    UserSettings,
)
from . import mutations
from .events import event_bus
from .history import HistoryAuthor, HistoryEntry, HistoryStore, apply_undo
from .idempotency import IdempotencyStore
from .rules import DONE_COLUMN_ID
from .storage import DATA_DIR, write_json_atomic

T = TypeVar("T")

logger = logging.getLogger("project_hub")

PROJECTS_FILE = "projects.json"
ARCHIVED_PROJECTS_FILE = "projects_archived.json"
SETTINGS_FILE = "settings.json"


class DatabaseError(Exception):
    """Raised when the projects or settings cannot be persisted."""


class ProjectsDatabase:
    """The projects and settings of one user, kept in memory and stored in `directory`.

    Active and archived projects live in separate files.
    """

    def __init__(
        self,
        directory: Path,
        on_change: Optional[Callable[[], None]] = None,
        on_mutation: Optional[Callable[[dict], None]] = None,
    ):
        self.directory = directory
        self.file = directory / PROJECTS_FILE
        self.archived_file = directory / ARCHIVED_PROJECTS_FILE
        self.settings_file = directory / SETTINGS_FILE
        self.history = HistoryStore(directory / "history")
        self.idempotency = IdempotencyStore(directory / "sync_idempotency.json")
        self._on_change = on_change
        self._on_mutation = on_mutation
        self._settings = UserSettings()
        self._projects_storage: List[Project] = []
        self._archived_projects_storage: List[Project] = []
        self._lock = threading.Lock()

    def get_projects(self) -> List[Project]:
        return [p for p in self._projects_storage + self._archived_projects_storage if p is not None]

    def load_from_disk(self):
        self._archived_projects_storage = self.load_json_file(self.archived_file)
        self._projects_storage = self.load_json_file(self.file)
        self._settings = self._load_settings()

    def get_settings(self) -> UserSettings:
        return self._settings

    def save_settings(self, settings: UserSettings):
        with self._lock:
            try:
                write_json_atomic(self.settings_file, settings.model_dump(mode="json"))
            except OSError as e:
                raise DatabaseError(f"Failed to save settings: {e}") from e
            self._settings = settings
        if self._on_mutation is not None:
            self._on_mutation(
                {
                    "operation": "settings.update",
                    "payload": settings.model_dump(mode="json"),
                }
            )

    def apply_remote_state(
        self,
        projects: Optional[List[Project]],
        settings: Optional[UserSettings] = None,
    ) -> None:
        """Applies pulled remote state without triggering outbox mutation recording."""
        with self._lock:
            if settings is not None:
                try:
                    write_json_atomic(self.settings_file, settings.model_dump(mode="json"))
                except OSError as e:
                    raise DatabaseError(f"Failed to save settings: {e}") from e
                self._settings = settings
            if projects is not None:
                self._persist_locked(projects)

    def _load_settings(self) -> UserSettings:
        if not self.settings_file.exists():
            return UserSettings()
        try:
            with open(self.settings_file, "r", encoding="utf-8") as f:
                return UserSettings(**json.load(f))
        except Exception as e:
            logger.warning("Load error from %s, using default settings: %s", self.settings_file, e)
            return UserSettings()

    def save_to_disk(self, incoming_projects: List[Project], author: Optional[HistoryAuthor] = None):
        """Persists the projects, splitting active and archived into separate files.

        Files are written atomically and the in-memory state only changes
        once both files are safely on disk.
        """
        with self._lock:
            prev_dump = [p.model_dump(mode="json") for p in self.get_projects()]
            self._persist_locked(incoming_projects)
            current = self.get_projects()
        if author is not None:
            self.history.record(
                author=author,
                operation="bulk.replace",
                summary=f"Replaced project list ({len(current)} projects)",
                previous_state={"projects": prev_dump},
                current_projects=current,
            )

    def _persist_locked(self, projects: List[Project]):
        sanitized = self.sanitize_projects(projects)
        try:
            self._write_json_atomic(self.file, sanitized["active"])
            self._write_json_atomic(self.archived_file, sanitized["archived"])
        except OSError as e:
            raise DatabaseError(f"Failed to save projects: {e}") from e

        self._projects_storage = sanitized["active"]
        self._archived_projects_storage = sanitized["archived"]
        if self._on_change is not None:
            self._on_change()

    def _mutate(
        self,
        fn: Callable[[List[Project]], Tuple[T, Optional[dict]]],
        author: Optional[HistoryAuthor] = None,
    ) -> T:
        """Runs `fn` on a deep copy of all projects under the lock and persists atomically.

        `fn` returns `(result, history_meta)` where `history_meta` is recorded if `author` is given.
        """
        with self._lock:
            working = [p.model_copy(deep=True) for p in self.get_projects()]
            result, meta = fn(working)
            self._persist_locked(working)
            current = self.get_projects()
        if author is not None and meta is not None:
            self.history.record(
                author=author,
                operation=meta["operation"],
                summary=meta["summary"],
                previous_state=meta["previous_state"],
                current_projects=current,
                project_id=meta.get("project_id"),
                project_name=meta.get("project_name"),
                target_id=meta.get("target_id"),
            )
        if self._on_mutation is not None and meta is not None and meta.get("sync"):
            self._on_mutation(meta["sync"])
        return result

    # --- Granular operations ---

    def get_project(self, project_id: str) -> Project:
        with self._lock:
            return mutations.find_project(self.get_projects(), project_id).model_copy(deep=True)

    def create_project(self, payload: ProjectCreate, author: Optional[HistoryAuthor] = None) -> Project:
        def op(ps: List[Project]):
            project = mutations.create_project(ps, payload)
            return project, {
                "operation": "project.create",
                "summary": f"Created project '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": project.id,
                "previous_state": {"project_id": project.id},
                "sync": {
                    "operation": "project.create",
                    "project_id": project.id,
                    "target_id": project.id,
                    "payload": {
                        "id": project.id,
                        "name": project.name,
                        "status": project.status.value,
                        "columns": [c.model_dump(mode="json") for c in project.columns],
                    },
                },
            }
        return self._mutate(op, author=author)

    def update_project(
        self,
        project_id: str,
        patch: ProjectPatch,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Project:
        def op(ps: List[Project]):
            existing = mutations.find_project(ps, project_id)
            base_rev = existing.revision
            prev_fields = {}
            for field in patch.model_fields_set:
                val = getattr(existing, field)
                prev_fields[field] = val.value if isinstance(val, ProjectStatus) else val
            project = mutations.update_project(ps, project_id, patch, expected_revision=expected_revision)
            changed = ", ".join(sorted(prev_fields.keys()))
            return project, {
                "operation": "project.update",
                "summary": f"Updated project '{project.name}' ({changed})",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": project.id,
                "previous_state": {"project_id": project.id, "fields": prev_fields},
                "sync": {
                    "operation": "project.update",
                    "project_id": project.id,
                    "target_id": project.id,
                    "base_revision": base_rev,
                    "payload": patch.model_dump(mode="json", exclude_unset=True),
                },
            }
        return self._mutate(op, author=author)

    def delete_project(
        self,
        project_id: str,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Project:
        def op(ps: List[Project]):
            idx = next((i for i, p in enumerate(ps) if p.id == project_id), None)
            existing = mutations.find_project(ps, project_id)
            base_rev = existing.revision
            deleted = mutations.delete_project(ps, project_id, expected_revision=expected_revision)
            return deleted, {
                "operation": "project.delete",
                "summary": f"Deleted project '{deleted.name}'",
                "project_id": deleted.id,
                "project_name": deleted.name,
                "target_id": deleted.id,
                "previous_state": {"project": deleted.model_dump(mode="json"), "index": idx or 0},
                "sync": {
                    "operation": "project.delete",
                    "project_id": deleted.id,
                    "target_id": deleted.id,
                    "base_revision": base_rev,
                    "payload": {},
                },
            }
        return self._mutate(op, author=author)

    def move_project(
        self,
        project_id: str,
        before: Optional[str] = None,
        status: Optional[ProjectStatus] = None,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Project:
        def op(ps: List[Project]):
            idx = next((i for i, p in enumerate(ps) if p.id == project_id), None)
            existing = mutations.find_project(ps, project_id)
            base_rev = existing.revision
            old_status = existing.status.value
            project = mutations.move_project(
                ps, project_id, before=before, status=status, expected_revision=expected_revision
            )
            sync_payload = {"before": before}
            if status is not None:
                sync_payload["status"] = status.value
            return project, {
                "operation": "project.move",
                "summary": f"Moved project '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": project.id,
                "previous_state": {"project_id": project.id, "index": idx or 0, "status": old_status},
                "sync": {
                    "operation": "project.move",
                    "project_id": project.id,
                    "target_id": project.id,
                    "base_revision": base_rev,
                    "payload": sync_payload,
                },
            }
        return self._mutate(op, author=author)

    def create_column(self, project_id: str, payload: ColumnCreate, author: Optional[HistoryAuthor] = None) -> Column:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            col = mutations.create_column(ps, project_id, payload)
            return col, {
                "operation": "column.create",
                "summary": f"Added column '{col.title}' to '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": col.id,
                "previous_state": {"project_id": project.id, "column_id": col.id},
                "sync": {
                    "operation": "column.create",
                    "project_id": project.id,
                    "column_id": col.id,
                    "target_id": col.id,
                    "payload": {"id": col.id, "title": col.title},
                },
            }
        return self._mutate(op, author=author)

    def update_column(
        self, project_id: str, column_id: str, patch: ColumnPatch, author: Optional[HistoryAuthor] = None
    ) -> Column:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            old_title = mutations.find_column(project, column_id).title
            col = mutations.update_column(ps, project_id, column_id, patch)
            return col, {
                "operation": "column.update",
                "summary": f"Renamed column '{old_title}' to '{col.title}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": col.id,
                "previous_state": {"project_id": project.id, "column_id": col.id, "title": old_title},
                "sync": {
                    "operation": "column.update",
                    "project_id": project.id,
                    "column_id": col.id,
                    "target_id": col.id,
                    "payload": patch.model_dump(mode="json", exclude_unset=True),
                },
            }
        return self._mutate(op, author=author)

    def delete_column(self, project_id: str, column_id: str, author: Optional[HistoryAuthor] = None) -> Column:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            idx = next((i for i, c in enumerate(project.columns) if c.id == column_id), 0)
            col = mutations.delete_column(ps, project_id, column_id)
            return col, {
                "operation": "column.delete",
                "summary": f"Deleted column '{col.title}' from '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": col.id,
                "previous_state": {"project_id": project.id, "column": col.model_dump(mode="json"), "index": idx},
                "sync": {
                    "operation": "column.delete",
                    "project_id": project.id,
                    "column_id": col.id,
                    "target_id": col.id,
                    "payload": {},
                },
            }
        return self._mutate(op, author=author)

    def move_column(
        self, project_id: str, column_id: str, before: Optional[str] = None, author: Optional[HistoryAuthor] = None
    ) -> Column:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            idx = next((i for i, c in enumerate(project.columns) if c.id == column_id), 0)
            col = mutations.move_column(ps, project_id, column_id, before=before)
            return col, {
                "operation": "column.move",
                "summary": f"Reordered column '{col.title}' in '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": col.id,
                "previous_state": {"project_id": project.id, "column_id": col.id, "index": idx},
                "sync": {
                    "operation": "column.move",
                    "project_id": project.id,
                    "column_id": col.id,
                    "target_id": col.id,
                    "payload": {"before": before},
                },
            }
        return self._mutate(op, author=author)

    def create_task(
        self, project_id: str, column_id: str, payload: TaskCreate, author: Optional[HistoryAuthor] = None
    ) -> Tuple[Project, Task]:
        def op(ps: List[Project]):
            existing_proj = mutations.find_project(ps, project_id)
            old_status = existing_proj.status.value
            col = mutations.find_column(existing_proj, column_id)
            col_title = col.title
            project, task = mutations.create_task(ps, project_id, column_id, payload)
            return (project, task), {
                "operation": "task.create",
                "summary": f"Created '{task.content}' in {col_title}",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": str(task.id),
                "previous_state": {
                    "project_id": project.id,
                    "task_id": task.id,
                    "project_status": old_status,
                },
                "sync": {
                    "operation": "task.create",
                    "project_id": project.id,
                    "column_id": column_id,
                    "target_id": str(task.id),
                    "payload": {
                        "id": task.id,
                        "content": task.content,
                        "description": task.description or "",
                        "color": task.color or "#475569",
                        "icon": task.icon or "📄",
                        "checklistTitle": task.checklistTitle or "",
                        "checklist": [i.model_dump(mode="json") for i in (task.checklist or [])],
                        "notes": task.notes or "",
                        "completedAt": task.completedAt,
                    },
                },
            }
        return self._mutate(op, author=author)

    def update_task(
        self,
        project_id: str,
        task_id: int,
        patch: TaskPatch,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Task:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            _, _, existing_task = mutations.find_task(project, task_id)
            base_rev = existing_task.revision
            prev_fields = {}
            for field in patch.model_fields_set:
                val = getattr(existing_task, field)
                if field == "checklist" and val is not None:
                    prev_fields[field] = [i.model_dump(mode="json") for i in val]
                else:
                    prev_fields[field] = val
            task = mutations.update_task(ps, project_id, task_id, patch, expected_revision=expected_revision)
            return task, {
                "operation": "task.update",
                "summary": f"Updated '{task.content}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": str(task.id),
                "previous_state": {
                    "project_id": project.id,
                    "task_id": task.id,
                    "fields": prev_fields,
                },
                "sync": {
                    "operation": "task.update",
                    "project_id": project.id,
                    "target_id": str(task.id),
                    "base_revision": base_rev,
                    "payload": patch.model_dump(mode="json", exclude_unset=True),
                },
            }
        return self._mutate(op, author=author)

    def delete_task(
        self,
        project_id: str,
        task_id: int,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Task:
        def op(ps: List[Project]):
            project = mutations.find_project(ps, project_id)
            col, idx, existing_task = mutations.find_task(project, task_id)
            base_rev = existing_task.revision
            col_id = col.id if col is not None else None
            deleted = mutations.delete_task(ps, project_id, task_id, expected_revision=expected_revision)
            return deleted, {
                "operation": "task.delete",
                "summary": f"Deleted '{deleted.content}'",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": str(deleted.id),
                "previous_state": {
                    "project_id": project.id,
                    "column_id": col_id,
                    "index": idx,
                    "task": deleted.model_dump(mode="json"),
                },
                "sync": {
                    "operation": "task.delete",
                    "project_id": project.id,
                    "target_id": str(deleted.id),
                    "base_revision": base_rev,
                    "payload": {},
                },
            }
        return self._mutate(op, author=author)

    def move_task(
        self,
        project_id: str,
        task_id: int,
        target_column_id: str,
        before: Optional[int] = None,
        author: Optional[HistoryAuthor] = None,
        expected_revision: Optional[int] = None,
    ) -> Tuple[Project, Task]:
        def op(ps: List[Project]):
            project_before = mutations.find_project(ps, project_id)
            old_status = project_before.status.value
            src_col, old_idx, existing_task = mutations.find_task(project_before, task_id)
            base_rev = existing_task.revision
            old_cid = src_col.id if src_col is not None else None
            old_completed = existing_task.completedAt
            dst_title = mutations.find_column(project_before, target_column_id).title
            project, task = mutations.move_task(
                ps,
                project_id,
                task_id,
                target_column_id,
                before=before,
                expected_revision=expected_revision,
            )
            action = f"Reordered '{task.content}' in {dst_title}" if old_cid == target_column_id else f"Moved '{task.content}' to {dst_title}"
            return (project, task), {
                "operation": "task.move",
                "summary": action,
                "project_id": project.id,
                "project_name": project.name,
                "target_id": str(task.id),
                "previous_state": {
                    "project_id": project.id,
                    "task_id": task.id,
                    "column_id": old_cid,
                    "index": old_idx,
                    "completedAt": old_completed,
                    "project_status": old_status,
                },
                "sync": {
                    "operation": "task.move",
                    "project_id": project.id,
                    "target_id": str(task.id),
                    "base_revision": base_rev,
                    "payload": {"column": target_column_id, "before": before},
                },
            }
        return self._mutate(op, author=author)

    def archive_tasks(
        self,
        project_id: str,
        task_ids: Optional[List[int]] = None,
        older_than_days: Optional[int] = None,
        author: Optional[HistoryAuthor] = None,
    ) -> Tuple[Project, List[Task]]:
        def op(ps: List[Project]):
            project_before = mutations.find_project(ps, project_id)
            done = next((c for c in project_before.columns if c.id == DONE_COLUMN_ID), None)
            index_map = {t.id: i for i, t in enumerate(done.tasks)} if done else {}
            project, archived = mutations.archive_project_tasks(
                ps, project_id, task_ids=task_ids, older_than_days=older_than_days
            )
            if not archived:
                return (project, archived), None
            return (project, archived), {
                "operation": "task.archive",
                "summary": f"Archived {len(archived)} task(s) in '{project.name}'",
                "project_id": project.id,
                "project_name": project.name,
                "previous_state": {
                    "project_id": project.id,
                    "tasks": [
                        {"task": t.model_dump(mode="json"), "index": index_map.get(t.id, 0)}
                        for t in archived
                    ],
                },
                "sync": {
                    "operation": "task.archive",
                    "project_id": project.id,
                    "payload": {"task_ids": [t.id for t in archived]},
                },
            }
        return self._mutate(op, author=author)

    def restore_task(
        self, project_id: str, task_id: int, author: Optional[HistoryAuthor] = None
    ) -> Tuple[Project, Task]:
        def op(ps: List[Project]):
            project_before = mutations.find_project(ps, project_id)
            arch_idx = next((i for i, t in enumerate(project_before.archivedTasks) if t.id == task_id), 0)
            old_completed = (
                project_before.archivedTasks[arch_idx].completedAt
                if arch_idx < len(project_before.archivedTasks)
                else None
            )
            project, task = mutations.restore_project_task(ps, project_id, task_id)
            return (project, task), {
                "operation": "task.restore",
                "summary": f"Restored '{task.content}' from archive",
                "project_id": project.id,
                "project_name": project.name,
                "target_id": str(task.id),
                "previous_state": {
                    "project_id": project.id,
                    "task_id": task.id,
                    "archived_index": arch_idx,
                    "completedAt": old_completed,
                },
                "sync": {
                    "operation": "task.restore",
                    "project_id": project.id,
                    "target_id": str(task.id),
                    "payload": {},
                },
            }
        return self._mutate(op, author=author)

    # --- History undo & snapshot restore ---

    def undo_operation(self, op_id: str, author: HistoryAuthor) -> Tuple[HistoryEntry, List[Project]]:
        target = self.history.get_operation(op_id)
        if target is None:
            raise mutations.NotFoundError(f"History entry not found: {op_id}")
        with self._lock:
            prev_dump = [p.model_dump(mode="json") for p in self.get_projects()]
            working = [p.model_copy(deep=True) for p in self.get_projects()]
            apply_undo(working, target)
            self._persist_locked(working)
            current = self.get_projects()
        self.history.mark_undone(op_id)
        entry = self.history.record(
            author=author,
            operation="history.undo",
            summary=f"Undid: {target.summary}",
            previous_state={"projects": prev_dump},
            current_projects=current,
            project_id=target.project_id,
            project_name=target.project_name,
            target_id=op_id,
        )
        return entry, current

    def restore_snapshot(self, snapshot_id: str, author: HistoryAuthor) -> Tuple[HistoryEntry, List[Project]]:
        restored = self.history.load_snapshot(snapshot_id)
        with self._lock:
            prev_dump = [p.model_dump(mode="json") for p in self.get_projects()]
            self._persist_locked(restored)
            current = self.get_projects()
        entry = self.history.record(
            author=author,
            operation="history.restore",
            summary=f"Restored snapshot {snapshot_id}",
            previous_state={"projects": prev_dump},
            current_projects=current,
            target_id=snapshot_id,
        )
        return entry, current

    def sanitize_projects(self, projects: List[Project]) -> dict[str, List[Project]]:
        """Splits projects into archived and non-archived (active / not started)."""
        archived = [p for p in projects if p.status == ProjectStatus.ARCHIVED]
        active = [p for p in projects if p.status != ProjectStatus.ARCHIVED]
        return {"active": active, "archived": archived}

    def load_json_file(self, file_path: Path) -> List[Project]:
        """Loads projects from a specified JSON file."""
        if file_path.exists() and file_path.stat().st_size > 0:
            try:
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read().strip()
                    if not content:
                        return []
                    data = json.loads(content)
                    return [Project(**p) for p in data] if data else []
            except Exception as e:
                logger.warning("Load error from %s: %s", file_path, e)
                return []
        return []

    @staticmethod
    def _write_json_atomic(path: Path, projects: List[Project]):
        write_json_atomic(path, [p.model_dump(mode="json") for p in projects])


class DatabaseRegistry:
    """One ProjectsDatabase per user, stored in `<data_dir>/users/<user_id>/` and loaded on first use."""

    def __init__(self, data_dir: Optional[Path] = None):
        self.data_dir = Path(data_dir or DATA_DIR)
        self.users_dir = self.data_dir / "users"
        self.trash_dir = self.data_dir / "deleted"
        self._databases: dict[str, ProjectsDatabase] = {}
        self._mutation_callback: Optional[Callable[[str, dict], None]] = None
        self._lock = threading.Lock()

    def set_mutation_callback(self, callback: Optional[Callable[[str, dict], None]]) -> None:
        with self._lock:
            self._mutation_callback = callback
            for uid, db in self._databases.items():
                db._on_mutation = (lambda meta, u=uid, cb=callback: cb(u, meta)) if callback is not None else None

    def user_dir(self, user_id: str) -> Path:
        # User ids are generated by the server (hex), but never trust them as path components.
        if not user_id or not user_id.isalnum():
            raise ValueError(f"Invalid user id: {user_id!r}")
        return self.users_dir / user_id

    def get(self, user_id: str) -> ProjectsDatabase:
        with self._lock:
            db = self._databases.get(user_id)
            if db is None:
                cb = self._mutation_callback
                db = ProjectsDatabase(
                    self.user_dir(user_id),
                    on_change=lambda uid=user_id: event_bus.publish(uid, "projects_changed"),
                    on_mutation=(lambda meta, uid=user_id, fn=cb: fn(uid, meta)) if cb is not None else None,
                )
                db.load_from_disk()
                self._databases[user_id] = db
            return db

    def trash(self, user_id: str) -> Optional[Path]:
        """Moves a user's data to `<data_dir>/deleted/<user_id>-<timestamp>/`; returns the new path."""
        with self._lock:
            self._databases.pop(user_id, None)
            source = self.user_dir(user_id)
            if not source.exists():
                return None
            self.trash_dir.mkdir(parents=True, exist_ok=True)
            target = self.trash_dir / f"{user_id}-{time.strftime('%Y%m%d-%H%M%S')}"
            os.replace(source, target)
            return target

    def adopt_legacy_data(self, user_id: str) -> bool:
        """Moves pre-multi-user data (`<data_dir>/projects*.json`) into the user's folder.

        Only happens when that user has no data yet, so nothing is ever overwritten.
        """
        legacy = [self.data_dir / PROJECTS_FILE, self.data_dir / ARCHIVED_PROJECTS_FILE]
        legacy = [f for f in legacy if f.exists()]
        target = self.user_dir(user_id)
        if not legacy or (target / PROJECTS_FILE).exists() or (target / ARCHIVED_PROJECTS_FILE).exists():
            return False
        with self._lock:
            target.mkdir(parents=True, exist_ok=True)
            for f in legacy:
                os.replace(f, target / f.name)
            self._databases.pop(user_id, None)
        return True
