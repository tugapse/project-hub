"""Data models for Main <-> Shadow synchronization."""

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class SyncStatus(str, Enum):
    DISABLED = "disabled"
    SYNCED = "synced"
    SYNCING = "syncing"
    OFFLINE = "offline"
    CONFLICT = "conflict"
    ERROR = "error"


class SyncConfig(BaseModel):
    remote_url: str
    token: str
    device_name: str = "shadow"
    enabled: bool = True
    poll_interval_seconds: int = Field(default=30, ge=5, le=3600)


class OutboxOp(BaseModel):
    """A single local mutation waiting to be pushed to the Main server."""

    op_id: str
    timestamp: str
    operation: str
    project_id: Optional[str] = None
    column_id: Optional[str] = None
    target_id: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)
    base_revision: Optional[int] = None
    force: bool = False


class SyncConflictRecord(BaseModel):
    """A genuine conflict that requires user resolution in the Shadow UI."""

    conflict_id: str
    op_id: str
    entity_kind: str  # "project" | "task"
    project_id: str
    target_id: str
    label: str
    action: str
    conflicting_fields: List[str] = Field(default_factory=list)
    local_fields: Dict[str, Any] = Field(default_factory=dict)
    server_fields: Dict[str, Any] = Field(default_factory=dict)
    server_entity: Optional[Dict[str, Any]] = None
    deleted_on_server: bool = False
    created_at: str


class SyncStateSnapshot(BaseModel):
    """Public sync status returned by `/api/sync/status` and SSE updates."""

    linked: bool = False
    remote_url: Optional[str] = None
    device_name: Optional[str] = None
    status: SyncStatus = SyncStatus.DISABLED
    pending_count: int = 0
    conflict_count: int = 0
    last_synced_at: Optional[str] = None
    last_error: Optional[str] = None


class ConflictResolveRequest(BaseModel):
    resolution: str = Field(..., pattern="^(keep_local|keep_server)$")
