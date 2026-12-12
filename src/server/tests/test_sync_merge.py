"""Unit tests for 3-way field-level merge logic."""

from server.entities.dto import Column, Project, ProjectStatus, Task
from server.services.sync.merge import (
    AutoMergeResult,
    MergeConflict,
    merge_project_update,
    merge_task_move,
    merge_task_update,
)
from server.services.sync.models import OutboxOp


def _op(operation: str, payload: dict, *, project_id="p1", target_id="10", base_revision=1) -> OutboxOp:
    return OutboxOp(
        op_id="op-1",
        timestamp="2026-01-01T00:00:00Z",
        operation=operation,
        project_id=project_id,
        target_id=target_id,
        payload=payload,
        base_revision=base_revision,
    )


def test_task_update_disjoint_fields_auto_merges():
    base = {"id": 10, "content": "Original", "description": "Old desc", "notes": "", "revision": 1}
    server = {"id": 10, "content": "Renamed on Main", "description": "Old desc", "notes": "", "revision": 2}
    op = _op("task.update", {"description": "Edited offline"})

    outcome = merge_task_update(op, base, server)
    assert isinstance(outcome, AutoMergeResult)
    assert outcome.merged_payload == {"description": "Edited offline"}
    assert outcome.next_revision == 2


def test_task_update_same_field_different_values_conflicts():
    base = {"id": 10, "content": "Original", "description": "Old desc", "revision": 1}
    server = {"id": 10, "content": "Original", "description": "Main edit", "revision": 2}
    op = _op("task.update", {"description": "Shadow edit"})

    outcome = merge_task_update(op, base, server)
    assert isinstance(outcome, MergeConflict)
    assert outcome.conflicting_fields == ["description"]
    assert outcome.local_fields == {"description": "Shadow edit"}
    assert outcome.server_fields == {"description": "Main edit"}


def test_task_update_same_field_identical_value_auto_merges_noop():
    base = {"id": 10, "content": "Original", "description": "Old", "revision": 1}
    server = {"id": 10, "content": "Original", "description": "Same", "revision": 2}
    op = _op("task.update", {"description": "Same"})

    outcome = merge_task_update(op, base, server)
    assert isinstance(outcome, AutoMergeResult)
    assert outcome.merged_payload == {}


def test_project_update_disjoint_fields_auto_merges():
    base = Project(id="p1", name="Alpha", status=ProjectStatus.NOT_STARTED, columns=[], revision=1)
    server = {"id": "p1", "name": "Alpha", "status": "active", "revision": 2}
    op = _op("project.update", {"name": "Alpha Renamed"}, target_id="p1")

    outcome = merge_project_update(op, base, server)
    assert isinstance(outcome, AutoMergeResult)
    assert outcome.merged_payload == {"name": "Alpha Renamed"}
    assert outcome.next_revision == 2


def test_task_move_auto_merges_when_server_only_edited_fields():
    server_task = {"id": 10, "content": "Edited on Main", "revision": 2}
    op = _op("task.move", {"column": "in-progress", "before": None})

    outcome = merge_task_move(op, base_column_id="todo", server_column_id="todo", server_task=server_task)
    assert isinstance(outcome, AutoMergeResult)
    assert outcome.next_revision == 2


def test_task_move_conflicts_when_server_moved_to_another_column():
    server_task = {"id": 10, "content": "Task", "revision": 2}
    op = _op("task.move", {"column": "in-progress", "before": None})

    outcome = merge_task_move(op, base_column_id="todo", server_column_id="done", server_task=server_task)
    assert isinstance(outcome, MergeConflict)
    assert outcome.conflicting_fields == ["column"]
    assert outcome.local_fields == {"column": "in-progress"}
    assert outcome.server_fields == {"column": "done"}
