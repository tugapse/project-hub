"""Per-user idempotency key store for safe shadow-to-main push retries."""

import json
import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from .storage import write_json_atomic

logger = logging.getLogger("project_hub")

DEFAULT_MAX_ENTRIES = 500
DEFAULT_TTL_SECONDS = 7 * 24 * 60 * 60


class IdempotencyStore:
    """Bounded, TTL-pruned map of `X-Idempotency-Key` -> cached HTTP response."""

    def __init__(
        self,
        file_path: Path,
        max_entries: int = DEFAULT_MAX_ENTRIES,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ):
        self.file_path = file_path
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._loaded = False
        self._entries: Dict[str, Dict[str, Any]] = {}

    def _ensure_loaded_locked(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        if not self.file_path.exists():
            self._entries = {}
            return
        try:
            data = json.loads(self.file_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self._entries = data
        except Exception as e:
            logger.warning("Failed to read idempotency store %s: %s", self.file_path, e)
            self._entries = {}

    def _prune_locked(self, now: float) -> bool:
        changed = False
        if self.ttl_seconds > 0:
            cutoff = now - self.ttl_seconds
            expired = [k for k, v in self._entries.items() if float(v.get("created_at", 0)) < cutoff]
            for k in expired:
                self._entries.pop(k, None)
                changed = True
        if len(self._entries) > self.max_entries:
            ordered = sorted(self._entries.items(), key=lambda item: float(item[1].get("created_at", 0)))
            excess = len(self._entries) - self.max_entries
            for k, _ in ordered[:excess]:
                self._entries.pop(k, None)
                changed = True
        return changed

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        if not key:
            return None
        now = time.time()
        with self._lock:
            self._ensure_loaded_locked()
            entry = self._entries.get(key)
            if entry is None:
                return None
            if self.ttl_seconds > 0 and float(entry.get("created_at", 0)) < now - self.ttl_seconds:
                self._entries.pop(key, None)
                return None
            return dict(entry)

    def put(
        self,
        key: str,
        status_code: int,
        body: Any,
        headers: Optional[Dict[str, str]] = None,
    ) -> None:
        if not key:
            return
        now = time.time()
        with self._lock:
            self._ensure_loaded_locked()
            self._entries[key] = {
                "status_code": status_code,
                "body": body,
                "headers": dict(headers or {}),
                "created_at": now,
            }
            self._prune_locked(now)
            try:
                write_json_atomic(self.file_path, self._entries)
            except OSError as e:
                logger.warning("Failed to persist idempotency store %s: %s", self.file_path, e)
