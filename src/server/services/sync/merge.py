"""Pure 3-way field-level merge helpers for Shadow <-> Main conflict resolution."""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from ...entities.dto import Project
from .models import OutboxOp

TRACKED_TASK_FIELDS = (
    "content",
    "description",
    "color",
    "icon",
    "checklistTitle",
    "checklist",
    "notes",
    "completedAt",
)

TRACKED_PROJECT_FIELDS = ("name", "status")


@dataclass
class AutoMergeResult:
    """The operation can be replayed cleanly against the newer server revision."""

    merged_payload: Dict[str, Any]
    next_revision: int


@dataclass
class MergeConflict:
    """Both sides modified overlapping fields; user decision is required."""

    entity_kind: str  # "project" | "task"
    label: str
    action: str
    conflicting_fields: List[str] = field(default_factory=list)
    local_fields: Dict[str, Any] = field(default_factory=dict)
    server_fields: Dict[str, Any] = field(default_factory=dict)
    server_entity: Optional[Dict[str, Any]] = None
    deleted_on_server: bool = False


def find_project_in_snapshot(projects: List[Project], project_id: str) -> Optional[Project]:
    for p in projects:
        if p.id == project_id:
            return p
    return None


def find_task_in_project(project: Project, task_id: int) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Returns `(column_id_or_None_if_archived, task_dict)` or `(None, None)` if absent."""
    for col in project.columns:
        for t in col.tasks:
            if t.id == task_id:
                return col.id, t.model_dump(mode="json")
    for t in project.archivedTasks:
        if t.id == task_id:
            return None, t.model_dump(mode="json")
    return None, None


def _normalize_value(value: Any) -> Any:
    if value is None:
        return None
    if hasattr(value, "value"):
        return value.value
    return value


def merge_task_update(
    op: OutboxOp,
    base_task: Optional[Dict[str, Any]],
    server_task: Dict[str, Any],
) -> AutoMergeResult | MergeConflict:
    """Attempts a field-level 3-way merge for a `task.update` 409 conflict."""
    patch = dict(op.payload)
    server_rev = int(server_task.get("revision", 1))
    label = str(server_task.get("content") or patch.get("content") or f"Task {op.target_id}")

    # Without a common ancestor, check if all patched fields already match the server.
    if base_task is None:
        diff_fields = [k for k, v in patch.items() if _normalize_value(server_task.get(k)) != _normalize_value(v)]
        if not diff_fields:
            return AutoMergeResult(merged_payload={}, next_revision=server_rev)
        return MergeConflict(
            entity_kind="task",
            label=label,
            action="update task",
            conflicting_fields=diff_fields,
            local_fields={k: patch[k] for k in diff_fields},
            server_fields={k: server_task.get(k) for k in diff_fields},
            server_entity=server_task,
        )

    local_changed = {
        k: v
        for k, v in patch.items()
        if k in TRACKED_TASK_FIELDS and _normalize_value(v) != _normalize_value(base_task.get(k))
    }
    if not local_changed:
        return AutoMergeResult(merged_payload={}, next_revision=server_rev)

    remote_changed = {
        k
        for k in TRACKED_TASK_FIELDS
        if _normalize_value(server_task.get(k)) != _normalize_value(base_task.get(k))
    }

    conflicting: List[str] = []
    for k, local_val in local_changed.items():
        if k in remote_changed and _normalize_value(server_task.get(k)) != _normalize_value(local_val):
            conflicting.append(k)

    if conflicting:
        return MergeConflict(
            entity_kind="task",
            label=label,
            action="update task",
            conflicting_fields=sorted(conflicting),
            local_fields={k: local_changed[k] for k in conflicting},
            server_fields={k: server_task.get(k) for k in conflicting},
            server_entity=server_task,
        )

    # Disjoint fields (or identical edits on both sides) -> auto-merge!
    merged_patch = {
        k: v for k, v in local_changed.items() if _normalize_value(server_task.get(k)) != _normalize_value(v)
    }
    return AutoMergeResult(merged_payload=merged_patch, next_revision=server_rev)


def merge_project_update(
    op: OutboxOp,
    base_project: Optional[Project],
    server_project: Dict[str, Any],
) -> AutoMergeResult | MergeConflict:
    """Attempts a field-level 3-way merge for a `project.update` 409 conflict."""
    patch = dict(op.payload)
    server_rev = int(server_project.get("revision", 1))
    label = str(server_project.get("name") or patch.get("name") or f"Project {op.project_id}")
    base_dict = base_project.model_dump(mode="json") if base_project is not None else None

    if base_dict is None:
        diff_fields = [k for k, v in patch.items() if _normalize_value(server_project.get(k)) != _normalize_value(v)]
        if not diff_fields:
            return AutoMergeResult(merged_payload={}, next_revision=server_rev)
        return MergeConflict(
            entity_kind="project",
            label=label,
            action="update project",
            conflicting_fields=diff_fields,
            local_fields={k: patch[k] for k in diff_fields},
            server_fields={k: server_project.get(k) for k in diff_fields},
            server_entity=server_project,
        )

    local_changed = {
        k: v
        for k, v in patch.items()
        if k in TRACKED_PROJECT_FIELDS and _normalize_value(v) != _normalize_value(base_dict.get(k))
    }
    if not local_changed:
        return AutoMergeResult(merged_payload={}, next_revision=server_rev)

    remote_changed = {
        k
        for k in TRACKED_PROJECT_FIELDS
        if _normalize_value(server_project.get(k)) != _normalize_value(base_dict.get(k))
    }

    conflicting = [
        k
        for k, local_val in local_changed.items()
        if k in remote_changed and _normalize_value(server_project.get(k)) != _normalize_value(local_val)
    ]

    if conflicting:
        return MergeConflict(
            entity_kind="project",
            label=label,
            action="update project",
            conflicting_fields=sorted(conflicting),
            local_fields={k: local_changed[k] for k in conflicting},
            server_fields={k: server_project.get(k) for k in conflicting},
            server_entity=server_project,
        )

    merged_patch = {
        k: v for k, v in local_changed.items() if _normalize_value(server_project.get(k)) != _normalize_value(v)
    }
    return AutoMergeResult(merged_payload=merged_patch, next_revision=server_rev)


def merge_task_move(
    op: OutboxOp,
    base_column_id: Optional[str],
    server_column_id: Optional[str],
    server_task: Dict[str, Any],
) -> AutoMergeResult | MergeConflict:
    """Attempts to auto-merge a `task.move` 409 conflict.

    Moving a task while the server only edited its fields (same column as base)
    auto-merges cleanly. Moving a task that was also moved to a different column
    on the server surfaces a conflict.
    """
    target_column = op.payload.get("column")
    server_rev = int(server_task.get("revision", 1))
    label = str(server_task.get("content") or f"Task {op.target_id}")

    # Already moved to the same column on server -> auto-merge with current revision.
    if server_column_id == target_column:
        return AutoMergeResult(merged_payload=dict(op.payload), next_revision=server_rev)

    # Server did not move the task across columns (only edited its fields) -> auto-merge!
    if base_column_id is not None and server_column_id == base_column_id:
        return AutoMergeResult(merged_payload=dict(op.payload), next_revision=server_rev)

    return MergeConflict(
        entity_kind="task",
        label=label,
        action="move task",
        conflicting_fields=["column"],
        local_fields={"column": target_column},
        server_fields={"column": server_column_id or "archived"},
        server_entity=server_task,
    )
