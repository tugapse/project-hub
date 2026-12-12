# --- Data Models ---
from typing import List, Optional
from pydantic import BaseModel, Field
from enum import Enum

class ProjectStatus(Enum):
    NOT_STARTED = "not_started"
    ACTIVE = "active"
    ARCHIVED = "archived"

class ChecklistItem(BaseModel):
    text: str
    completed: bool

class Task(BaseModel):
    id: int
    content: str
    description: Optional[str] = ""
    color: Optional[str] = "#ccc"
    icon: Optional[str] = "📄"
    checklistTitle:Optional[str] = "" 
    checklist: Optional[List[ChecklistItem]] = []
    notes: Optional[str] = ""
    # ISO 8601 time the task entered the "done" column; set and cleared by the client.
    completedAt: Optional[str] = None
    # Monotonic revision number incremented on every task edit/move.
    revision: int = 1

class Column(BaseModel):
    id: str
    title: str
    tasks: List[Task]

class Project(BaseModel):
    id: str
    name: str
    columns: List[Column]
    status:ProjectStatus = ProjectStatus.ACTIVE
    # Done tasks moved off the board after `UserSettings.archiveDoneAfterDays`.
    archivedTasks: List[Task] = []
    # Monotonic revision number incremented on project metadata/column changes.
    revision: int = 1


# --- Granular API Requests ---

class ProjectCreate(BaseModel):
    name: str = Field(..., min_length=1)
    id: Optional[str] = None
    status: ProjectStatus = ProjectStatus.NOT_STARTED
    columns: Optional[List[Column]] = None


class ProjectPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1)
    status: Optional[ProjectStatus] = None


class ProjectMoveRequest(BaseModel):
    before: Optional[str] = None
    status: Optional[ProjectStatus] = None


class ColumnCreate(BaseModel):
    title: str = Field(..., min_length=1)
    id: Optional[str] = None


class ColumnPatch(BaseModel):
    title: Optional[str] = Field(default=None, min_length=1)


class ColumnMoveRequest(BaseModel):
    before: Optional[str] = None


class TaskCreate(BaseModel):
    content: str = Field(..., min_length=1)
    id: Optional[int] = None
    description: str = ""
    color: str = "#475569"
    icon: str = "📄"
    checklistTitle: str = ""
    checklist: List[ChecklistItem] = Field(default_factory=list)
    notes: str = ""
    completedAt: Optional[str] = None


class TaskPatch(BaseModel):
    content: Optional[str] = Field(default=None, min_length=1)
    description: Optional[str] = None
    color: Optional[str] = None
    icon: Optional[str] = None
    checklistTitle: Optional[str] = None
    checklist: Optional[List[ChecklistItem]] = None
    notes: Optional[str] = None
    completedAt: Optional[str] = None


class TaskMoveRequest(BaseModel):
    column: str
    before: Optional[int] = None


class ArchiveTasksRequest(BaseModel):
    task_ids: Optional[List[int]] = None
    older_than_days: Optional[int] = Field(default=None, ge=0, le=3650)


# --- Settings ---

class Theme(Enum):
    LIGHT = "light"
    DARK = "dark"

class UserSettings(BaseModel):
    """Per-user preferences, editable from the web app."""
    # Done tasks older than this many days are archived; 0 disables archiving.
    archiveDoneAfterDays: int = Field(default=14, ge=0, le=3650)
    theme: Theme = Theme.LIGHT


# --- Auth ---

class LoginRequest(BaseModel):
    username: str
    password: str

class MeResponse(BaseModel):
    username: str
    token_kind: str

class DeviceCodeRequest(BaseModel):
    client_name: str = Field(default="API client", min_length=1, max_length=100)

class DeviceCodeResponse(BaseModel):
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_in: int
    interval: int

class DeviceTokenRequest(BaseModel):
    device_code: str

class DeviceTokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"

class DeviceInfoResponse(BaseModel):
    user_code: str
    client_name: str
    expires_in: int

class DeviceApproveRequest(BaseModel):
    user_code: str
    approve: bool
