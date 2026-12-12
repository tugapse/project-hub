import re
import time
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
)
from .rules import (
    archive_done_tasks,
    default_columns,
    maybe_activate_project,
    restore_archived_task,
    sync_task_completion,
)

T = TypeVar("T")


class NotFoundError(Exception):
    """Raised when a requested project, column, or task does not exist."""


class ConflictError(Exception):
    """Raised when an operation conflicts with existing state (e.g. duplicate id)."""


class RevisionConflictError(Exception):
    """Raised when `If-Match` revision does not match the current server revision."""

    def __init__(self, expected: int, actual: int, current: dict):
        super().__init__(f"Revision conflict: expected {expected}, current is {actual}")
        self.expected = expected
        self.actual = actual
        self.current = current


def _check_revision(entity, expected_revision: Optional[int]) -> None:
    if expected_revision is not None and entity.revision != expected_revision:
        raise RevisionConflictError(
            expected=expected_revision,
            actual=entity.revision,
            current=entity.model_dump(mode="json"),
        )


def _next_project_id(projects: List[Project]) -> str:
    existing = {p.id for p in projects}
    candidate = int(time.time() * 1000)
    while str(candidate) in existing:
        candidate += 1
    return str(candidate)


def _next_task_id(project: Project) -> int:
    existing = {t.id for col in project.columns for t in col.tasks}
    existing.update(t.id for t in project.archivedTasks)
    candidate = int(time.time() * 1000)
    while candidate in existing:
        candidate += 1
    return candidate


def _next_column_id(project: Project, title: str) -> str:
    existing = {c.id for c in project.columns}
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "column"
    if slug not in existing:
        return slug
    n = 2
    while f"{slug}-{n}" in existing:
        n += 1
    return f"{slug}-{n}"


def insert_before(items: List[T], item: T, before_id: Optional[object], key: Callable[[T], object]) -> None:
    """Inserts `item` immediately before the element matching `before_id`, or at the end if absent."""
    if before_id is not None:
        for idx, existing in enumerate(items):
            if key(existing) == before_id:
                items.insert(idx, item)
                return
    items.append(item)


def find_project(projects: List[Project], project_id: str) -> Project:
    for project in projects:
        if project.id == project_id:
            return project
    raise NotFoundError(f"Project not found: {project_id}")


def find_column(project: Project, column_id: str) -> Column:
    for col in project.columns:
        if col.id == column_id:
            return col
    raise NotFoundError(f"Column not found: {column_id}")


def find_task(project: Project, task_id: int) -> Tuple[Optional[Column], int, Task]:
    """Returns `(column_or_none_if_archived, index, task)` or raises `NotFoundError`."""
    for col in project.columns:
        for idx, task in enumerate(col.tasks):
            if task.id == task_id:
                return col, idx, task
    for idx, task in enumerate(project.archivedTasks):
        if task.id == task_id:
            return None, idx, task
    raise NotFoundError(f"Task not found: {task_id}")


# --- Project mutations ---

def create_project(projects: List[Project], payload: ProjectCreate) -> Project:
    name = payload.name.strip()
    if not name:
        raise ValueError("Project name cannot be empty")
    pid = payload.id or _next_project_id(projects)
    if any(p.id == pid for p in projects):
        raise ConflictError(f"Project already exists: {pid}")
    columns = [c.model_copy(deep=True) for c in payload.columns] if payload.columns is not None else default_columns()
    project = Project(id=pid, name=name, columns=columns, status=payload.status, archivedTasks=[])
    for col in project.columns:
        for task in col.tasks:
            sync_task_completion(task, col.id)
    maybe_activate_project(project)
    projects.append(project)
    return project


def update_project(
    projects: List[Project],
    project_id: str,
    patch: ProjectPatch,
    expected_revision: Optional[int] = None,
) -> Project:
    project = find_project(projects, project_id)
    _check_revision(project, expected_revision)
    fields = patch.model_fields_set
    if "name" in fields and patch.name is not None:
        name = patch.name.strip()
        if not name:
            raise ValueError("Project name cannot be empty")
        project.name = name
    if "status" in fields and patch.status is not None:
        project.status = patch.status
    project.revision += 1
    return project


def delete_project(
    projects: List[Project],
    project_id: str,
    expected_revision: Optional[int] = None,
) -> Project:
    for idx, project in enumerate(projects):
        if project.id == project_id:
            _check_revision(project, expected_revision)
            return projects.pop(idx)
    raise NotFoundError(f"Project not found: {project_id}")


def move_project(
    projects: List[Project],
    project_id: str,
    before: Optional[str] = None,
    status: Optional[ProjectStatus] = None,
    expected_revision: Optional[int] = None,
) -> Project:
    idx = next((i for i, p in enumerate(projects) if p.id == project_id), None)
    if idx is None:
        raise NotFoundError(f"Project not found: {project_id}")
    _check_revision(projects[idx], expected_revision)
    project = projects.pop(idx)
    if status is not None:
        project.status = status
    if before == project_id:
        projects.insert(idx, project)
    else:
        insert_before(projects, project, before, key=lambda p: p.id)
    project.revision += 1
    return project


# --- Column mutations ---

def create_column(projects: List[Project], project_id: str, payload: ColumnCreate) -> Column:
    project = find_project(projects, project_id)
    title = payload.title.strip()
    if not title:
        raise ValueError("Column title cannot be empty")
    cid = payload.id or _next_column_id(project, title)
    if any(c.id == cid for c in project.columns):
        raise ConflictError(f"Column already exists: {cid}")
    col = Column(id=cid, title=title, tasks=[])
    project.columns.append(col)
    project.revision += 1
    return col


def update_column(projects: List[Project], project_id: str, column_id: str, patch: ColumnPatch) -> Column:
    project = find_project(projects, project_id)
    col = find_column(project, column_id)
    if "title" in patch.model_fields_set and patch.title is not None:
        title = patch.title.strip()
        if not title:
            raise ValueError("Column title cannot be empty")
        col.title = title
    project.revision += 1
    return col


def delete_column(projects: List[Project], project_id: str, column_id: str) -> Column:
    project = find_project(projects, project_id)
    for idx, col in enumerate(project.columns):
        if col.id == column_id:
            project.revision += 1
            return project.columns.pop(idx)
    raise NotFoundError(f"Column not found: {column_id}")


def move_column(projects: List[Project], project_id: str, column_id: str, before: Optional[str] = None) -> Column:
    project = find_project(projects, project_id)
    idx = next((i for i, c in enumerate(project.columns) if c.id == column_id), None)
    if idx is None:
        raise NotFoundError(f"Column not found: {column_id}")
    col = project.columns.pop(idx)
    if before == column_id:
        project.columns.insert(idx, col)
    else:
        insert_before(project.columns, col, before, key=lambda c: c.id)
    project.revision += 1
    return col


# --- Task mutations ---

def create_task(projects: List[Project], project_id: str, column_id: str, payload: TaskCreate) -> Tuple[Project, Task]:
    project = find_project(projects, project_id)
    col = find_column(project, column_id)
    content = payload.content.strip()
    if not content:
        raise ValueError("Task content cannot be empty")
    tid = payload.id if payload.id is not None else _next_task_id(project)
    existing_ids = {t.id for c in project.columns for t in c.tasks} | {t.id for t in project.archivedTasks}
    if tid in existing_ids:
        raise ConflictError(f"Task already exists: {tid}")
    task = Task(
        id=tid,
        content=content,
        description=payload.description,
        color=payload.color,
        icon=payload.icon,
        checklistTitle=payload.checklistTitle,
        checklist=list(payload.checklist),
        notes=payload.notes,
        completedAt=payload.completedAt,
    )
    sync_task_completion(task, col.id)
    col.tasks.append(task)
    maybe_activate_project(project)
    return project, task


def update_task(
    projects: List[Project],
    project_id: str,
    task_id: int,
    patch: TaskPatch,
    expected_revision: Optional[int] = None,
) -> Task:
    project = find_project(projects, project_id)
    _, _, task = find_task(project, task_id)
    _check_revision(task, expected_revision)
    fields = patch.model_fields_set
    if "content" in fields and patch.content is not None:
        content = patch.content.strip()
        if not content:
            raise ValueError("Task content cannot be empty")
        task.content = content
    for field in ("description", "color", "icon", "checklistTitle", "checklist", "notes", "completedAt"):
        if field in fields:
            setattr(task, field, getattr(patch, field))
    task.revision += 1
    return task


def delete_task(
    projects: List[Project],
    project_id: str,
    task_id: int,
    expected_revision: Optional[int] = None,
) -> Task:
    project = find_project(projects, project_id)
    col, idx, task = find_task(project, task_id)
    _check_revision(task, expected_revision)
    if col is not None:
        return col.tasks.pop(idx)
    return project.archivedTasks.pop(idx)


def move_task(
    projects: List[Project],
    project_id: str,
    task_id: int,
    target_column_id: str,
    before: Optional[int] = None,
    expected_revision: Optional[int] = None,
) -> Tuple[Project, Task]:
    project = find_project(projects, project_id)
    target_col = find_column(project, target_column_id)
    source_col, idx, existing = find_task(project, task_id)
    _check_revision(existing, expected_revision)
    if source_col is not None:
        task = source_col.tasks.pop(idx)
    else:
        task = project.archivedTasks.pop(idx)

    if before == task_id:
        target_col.tasks.insert(idx if source_col is target_col else len(target_col.tasks), task)
    else:
        insert_before(target_col.tasks, task, before, key=lambda t: t.id)

    sync_task_completion(task, target_col.id)
    maybe_activate_project(project)
    task.revision += 1
    return project, task


def archive_project_tasks(
    projects: List[Project],
    project_id: str,
    task_ids: Optional[List[int]] = None,
    older_than_days: Optional[int] = None,
) -> Tuple[Project, List[Task]]:
    project = find_project(projects, project_id)
    archived = archive_done_tasks(project, task_ids=task_ids, older_than_days=older_than_days)
    for t in archived:
        t.revision += 1
    return project, archived


def restore_project_task(projects: List[Project], project_id: str, task_id: int) -> Tuple[Project, Task]:
    project = find_project(projects, project_id)
    task = restore_archived_task(project, task_id)
    if task is None:
        raise NotFoundError(f"Archived task not found: {task_id}")
    task.revision += 1
    return project, task
