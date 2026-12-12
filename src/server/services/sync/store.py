"""Thread-safe per-user persistence for Shadow sync state under `<user_dir>/sync/`."""

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from ...entities.dto import Project
from ..storage import write_json_atomic
from .models import OutboxOp, SyncConfig, SyncConflictRecord

logger = logging.getLogger("project_hub")


class SyncStore:
    """Manages config, outbox queue, conflicts, runtime state, and base snapshot for one user."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.config_file = directory / "config.json"
        self.outbox_file = directory / "outbox.jsonl"
        self.conflicts_file = directory / "conflicts.json"
        self.state_file = directory / "state.json"
        self.base_snapshot_file = directory / "base_snapshot.json"
        self._lock = threading.Lock()

    # --- Config ---

    def load_config(self) -> Optional[SyncConfig]:
        with self._lock:
            if not self.config_file.exists():
                return None
            try:
                data = json.loads(self.config_file.read_text(encoding="utf-8"))
                return SyncConfig(**data)
            except Exception as e:
                logger.warning("Failed to read sync config %s: %s", self.config_file, e)
                return None

    def save_config(self, config: SyncConfig) -> None:
        with self._lock:
            write_json_atomic(self.config_file, config.model_dump(mode="json"))
            try:
                os.chmod(self.config_file, 0o600)
            except OSError:
                pass

    def delete_config(self) -> bool:
        with self._lock:
            if not self.config_file.exists():
                return False
            self.config_file.unlink(missing_ok=True)
            return True

    # --- Outbox ---

    def list_outbox(self) -> List[OutboxOp]:
        with self._lock:
            return self._read_outbox_locked()

    def append_outbox(self, op: OutboxOp) -> None:
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            with open(self.outbox_file, "a", encoding="utf-8") as f:
                f.write(op.model_dump_json() + "\n")
                f.flush()

    def replace_outbox(self, ops: List[OutboxOp]) -> None:
        with self._lock:
            self._write_outbox_locked(ops)

    def remove_outbox_op(self, op_id: str) -> None:
        with self._lock:
            ops = [op for op in self._read_outbox_locked() if op.op_id != op_id]
            self._write_outbox_locked(ops)

    def update_outbox_op(self, updated: OutboxOp) -> None:
        with self._lock:
            ops = self._read_outbox_locked()
            for idx, op in enumerate(ops):
                if op.op_id == updated.op_id:
                    ops[idx] = updated
                    break
            self._write_outbox_locked(ops)

    def _read_outbox_locked(self) -> List[OutboxOp]:
        if not self.outbox_file.exists():
            return []
        ops: List[OutboxOp] = []
        with open(self.outbox_file, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    ops.append(OutboxOp.model_validate_json(line))
                except Exception as e:
                    logger.warning("Skipping corrupt outbox entry: %s", e)
        return ops

    def _write_outbox_locked(self, ops: List[OutboxOp]) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.outbox_file.with_suffix(".jsonl.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            for op in ops:
                f.write(op.model_dump_json() + "\n")
            f.flush()
        os.replace(tmp, self.outbox_file)

    # --- Conflicts ---

    def list_conflicts(self) -> List[SyncConflictRecord]:
        with self._lock:
            return self._read_conflicts_locked()

    def save_conflicts(self, conflicts: List[SyncConflictRecord]) -> None:
        with self._lock:
            write_json_atomic(
                self.conflicts_file,
                [c.model_dump(mode="json") for c in conflicts],
            )

    def add_conflict(self, record: SyncConflictRecord) -> None:
        with self._lock:
            conflicts = [c for c in self._read_conflicts_locked() if c.op_id != record.op_id]
            conflicts.append(record)
            write_json_atomic(
                self.conflicts_file,
                [c.model_dump(mode="json") for c in conflicts],
            )

    def pop_conflict(self, conflict_id: str) -> Optional[SyncConflictRecord]:
        with self._lock:
            conflicts = self._read_conflicts_locked()
            found: Optional[SyncConflictRecord] = None
            remaining: List[SyncConflictRecord] = []
            for c in conflicts:
                if c.conflict_id == conflict_id:
                    found = c
                else:
                    remaining.append(c)
            if found is not None:
                write_json_atomic(
                    self.conflicts_file,
                    [c.model_dump(mode="json") for c in remaining],
                )
            return found

    def _read_conflicts_locked(self) -> List[SyncConflictRecord]:
        if not self.conflicts_file.exists():
            return []
        try:
            data = json.loads(self.conflicts_file.read_text(encoding="utf-8"))
            return [SyncConflictRecord(**item) for item in data] if isinstance(data, list) else []
        except Exception as e:
            logger.warning("Failed to read sync conflicts %s: %s", self.conflicts_file, e)
            return []

    # --- Runtime State ---

    def load_state(self) -> Dict[str, Any]:
        with self._lock:
            if not self.state_file.exists():
                return {}
            try:
                data = json.loads(self.state_file.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

    def save_state(self, state: Dict[str, Any]) -> None:
        with self._lock:
            write_json_atomic(self.state_file, state)

    # --- Base Snapshot (common ancestor for 3-way merge) ---

    def load_base_snapshot(self) -> List[Project]:
        with self._lock:
            if not self.base_snapshot_file.exists():
                return []
            try:
                data = json.loads(self.base_snapshot_file.read_text(encoding="utf-8"))
                return [Project(**p) for p in data] if isinstance(data, list) else []
            except Exception as e:
                logger.warning("Failed to read base snapshot %s: %s", self.base_snapshot_file, e)
                return []

    def save_base_snapshot(self, projects: List[Project]) -> None:
        with self._lock:
            write_json_atomic(
                self.base_snapshot_file,
                [p.model_dump(mode="json") for p in projects],
            )
