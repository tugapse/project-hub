from datetime import datetime, timedelta, timezone
from typing import List, Optional

from ..entities.dto import Column, Project, ProjectStatus, Task

DONE_COLUMN_ID = "done"


def now_iso(now: Optional[datetime] = None) -> str:
    """Returns an ISO 8601 UTC timestamp with millisecond precision and trailing 'Z'."""
    dt = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return dt.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def default_columns() -> List[Column]:
    return [
        Column(id="todo", title="To Do", tasks=[]),
        Column(id="doing", title="Doing", tasks=[]),
        Column(id="done", title="Done", tasks=[]),
    ]


def sync_task_completion(task: Task, column_id: str, now: Optional[datetime] = None) -> None:
    """Stamps `completedAt` when entering the done column and clears it when leaving."""
    if column_id == DONE_COLUMN_ID:
        if not task.completedAt:
            task.completedAt = now_iso(now)
    else:
        task.completedAt = None


def has_started(project: Project) -> bool:
    """True when any task exists outside the first column."""
    return any(len(col.tasks) > 0 for col in project.columns[1:])


def maybe_activate_project(project: Project) -> bool:
    """Promotes a not-started project to active once a task leaves the first column."""
    if project.status == ProjectStatus.NOT_STARTED and has_started(project):
        project.status = ProjectStatus.ACTIVE
        return True
    return False


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def archive_done_tasks(
    project: Project,
    task_ids: Optional[List[int]] = None,
    older_than_days: Optional[int] = None,
    now: Optional[datetime] = None,
) -> List[Task]:
    """Moves matching tasks from the done column to `project.archivedTasks`.

    Returns the list of archived tasks.
    """
    done = next((c for c in project.columns if c.id == DONE_COLUMN_ID), None)
    if done is None:
        return []

    current = now or datetime.now(timezone.utc)
    stamp = now_iso(current)

    if task_ids is not None:
        id_set = set(task_ids)
        picked = [t for t in done.tasks if t.id in id_set]
        for t in picked:
            if not t.completedAt:
                t.completedAt = stamp
    elif older_than_days is not None:
        if older_than_days <= 0:
            return []
        cutoff = current - timedelta(days=older_than_days)
        picked = []
        for t in done.tasks:
            if not t.completedAt:
                t.completedAt = stamp
            completed_dt = _parse_iso(t.completedAt)
            if completed_dt is not None and completed_dt <= cutoff:
                picked.append(t)
    else:
        return []

    if not picked:
        return []

    picked_ids = {t.id for t in picked}
    done.tasks = [t for t in done.tasks if t.id not in picked_ids]
    project.archivedTasks = [*picked, *project.archivedTasks]
    return picked


def restore_archived_task(project: Project, task_id: int, now: Optional[datetime] = None) -> Optional[Task]:
    """Moves an archived task back to the head of the done column with a fresh `completedAt`."""
    done = next((c for c in project.columns if c.id == DONE_COLUMN_ID), None)
    if done is None:
        return None
    idx = next((i for i, t in enumerate(project.archivedTasks) if t.id == task_id), None)
    if idx is None:
        return None
    task = project.archivedTasks.pop(idx)
    task.completedAt = now_iso(now)
    done.tasks.insert(0, task)
    return task
