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

    def __init__(self, directory: Path):
        self.directory = directory
        self.file = directory / PROJECTS_FILE
        self.archived_file = directory / ARCHIVED_PROJECTS_FILE
        self.settings_file = directory / SETTINGS_FILE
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

    def _load_settings(self) -> UserSettings:
        if not self.settings_file.exists():
            return UserSettings()
        try:
            with open(self.settings_file, "r", encoding="utf-8") as f:
                return UserSettings(**json.load(f))
        except Exception as e:
            logger.warning("Load error from %s, using default settings: %s", self.settings_file, e)
            return UserSettings()

    def save_to_disk(self, incoming_projects: List[Project]):
        """Persists the projects, splitting active and archived into separate files.

        Files are written atomically and the in-memory state only changes
        once both files are safely on disk.
        """
        with self._lock:
            self._persist_locked(incoming_projects)

    def _persist_locked(self, projects: List[Project]):
        sanitized = self.sanitize_projects(projects)
        try:
            self._write_json_atomic(self.file, sanitized["active"])
            self._write_json_atomic(self.archived_file, sanitized["archived"])
        except OSError as e:
            raise DatabaseError(f"Failed to save projects: {e}") from e

        self._projects_storage = sanitized["active"]
        self._archived_projects_storage = sanitized["archived"]

    def _mutate(self, fn: Callable[[List[Project]], T]) -> T:
        """Runs `fn` on a deep copy of all projects under the lock and persists atomically."""
        with self._lock:
            working = [p.model_copy(deep=True) for p in self.get_projects()]
            result = fn(working)
            self._persist_locked(working)
            return result

    # --- Granular operations ---

    def get_project(self, project_id: str) -> Project:
        with self._lock:
            return mutations.find_project(self.get_projects(), project_id).model_copy(deep=True)

    def create_project(self, payload: ProjectCreate) -> Project:
        return self._mutate(lambda ps: mutations.create_project(ps, payload))

    def update_project(self, project_id: str, patch: ProjectPatch) -> Project:
        return self._mutate(lambda ps: mutations.update_project(ps, project_id, patch))

    def delete_project(self, project_id: str) -> Project:
        return self._mutate(lambda ps: mutations.delete_project(ps, project_id))

    def move_project(
        self,
        project_id: str,
        before: Optional[str] = None,
        status: Optional[ProjectStatus] = None,
    ) -> Project:
        return self._mutate(lambda ps: mutations.move_project(ps, project_id, before=before, status=status))

    def create_column(self, project_id: str, payload: ColumnCreate) -> Column:
        return self._mutate(lambda ps: mutations.create_column(ps, project_id, payload))

    def update_column(self, project_id: str, column_id: str, patch: ColumnPatch) -> Column:
        return self._mutate(lambda ps: mutations.update_column(ps, project_id, column_id, patch))

    def delete_column(self, project_id: str, column_id: str) -> Column:
        return self._mutate(lambda ps: mutations.delete_column(ps, project_id, column_id))

    def move_column(self, project_id: str, column_id: str, before: Optional[str] = None) -> Column:
        return self._mutate(lambda ps: mutations.move_column(ps, project_id, column_id, before=before))

    def create_task(self, project_id: str, column_id: str, payload: TaskCreate) -> Tuple[Project, Task]:
        return self._mutate(lambda ps: mutations.create_task(ps, project_id, column_id, payload))

    def update_task(self, project_id: str, task_id: int, patch: TaskPatch) -> Task:
        return self._mutate(lambda ps: mutations.update_task(ps, project_id, task_id, patch))

    def delete_task(self, project_id: str, task_id: int) -> Task:
        return self._mutate(lambda ps: mutations.delete_task(ps, project_id, task_id))

    def move_task(
        self,
        project_id: str,
        task_id: int,
        target_column_id: str,
        before: Optional[int] = None,
    ) -> Tuple[Project, Task]:
        return self._mutate(
            lambda ps: mutations.move_task(ps, project_id, task_id, target_column_id, before=before)
        )

    def archive_tasks(
        self,
        project_id: str,
        task_ids: Optional[List[int]] = None,
        older_than_days: Optional[int] = None,
    ) -> Tuple[Project, List[Task]]:
        return self._mutate(
            lambda ps: mutations.archive_project_tasks(
                ps, project_id, task_ids=task_ids, older_than_days=older_than_days
            )
        )

    def restore_task(self, project_id: str, task_id: int) -> Tuple[Project, Task]:
        return self._mutate(lambda ps: mutations.restore_project_task(ps, project_id, task_id))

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
        self._lock = threading.Lock()

    def user_dir(self, user_id: str) -> Path:
        # User ids are generated by the server (hex), but never trust them as path components.
        if not user_id or not user_id.isalnum():
            raise ValueError(f"Invalid user id: {user_id!r}")
        return self.users_dir / user_id

    def get(self, user_id: str) -> ProjectsDatabase:
        with self._lock:
            db = self._databases.get(user_id)
            if db is None:
                db = ProjectsDatabase(self.user_dir(user_id))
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
