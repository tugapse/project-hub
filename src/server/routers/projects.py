import hashlib
import json
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from ..entities.dto import (
    ArchiveTasksRequest,
    Column,
    ColumnCreate,
    ColumnMoveRequest,
    ColumnPatch,
    Project,
    ProjectCreate,
    ProjectMoveRequest,
    ProjectPatch,
    Task,
    TaskCreate,
    TaskMoveRequest,
    TaskPatch,
)
from ..security import Principal, require_auth, user_database
from ..services.database import DatabaseError, ProjectsDatabase
from ..services.history import author_from_principal
from ..services.idempotency import IdempotencyStore
from ..services.mutations import ConflictError, NotFoundError, RevisionConflictError

router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])


def _parse_if_match(if_match: Optional[str]) -> Optional[int]:
    """Parses `If-Match` header into an integer revision, or None if omitted / '*'."""
    if not if_match:
        return None
    val = if_match.strip()
    if val == "*":
        return None
    if val.startswith("W/"):
        val = val[2:].strip()
    val = val.strip('"')
    try:
        return int(val)
    except ValueError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Invalid If-Match revision: {if_match}",
        ) from e


def _handle(fn):
    try:
        return fn()
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except RevisionConflictError as e:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": str(e),
                "code": "revision_conflict",
                "expected": e.expected,
                "actual": e.actual,
                "current": e.current,
            },
        )
    except ConflictError as e:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except DatabaseError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e


def _set_etag(response: Response, revision: int) -> None:
    response.headers["ETag"] = f'"{revision}"'


def _projects_etag(projects: List[Project]) -> str:
    raw = json.dumps(
        [p.model_dump(mode="json") for p in projects],
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return f'"{hashlib.sha256(raw).hexdigest()[:20]}"'


def _etag_matches(if_none_match: Optional[str], etag: str) -> bool:
    if not if_none_match:
        return False
    target = etag.strip().strip('"')
    for token in if_none_match.split(","):
        cleaned = token.strip()
        if cleaned == "*":
            return True
        if cleaned.startswith("W/"):
            cleaned = cleaned[2:].strip()
        if cleaned.strip('"') == target:
            return True
    return False


def _idempotency_store(database: ProjectsDatabase) -> Optional[IdempotencyStore]:
    store = getattr(database, "idempotency", None)
    return store if isinstance(store, IdempotencyStore) else None


def _replay_cached(database: ProjectsDatabase, key: Optional[str]) -> Optional[Response]:
    store = _idempotency_store(database)
    if store is None or not key:
        return None
    cached = store.get(key)
    if cached is None:
        return None
    status_code = int(cached["status_code"])
    headers = cached.get("headers") or {}
    if status_code == status.HTTP_204_NO_CONTENT:
        return Response(status_code=status_code, headers=headers)
    return JSONResponse(status_code=status_code, content=cached.get("body"), headers=headers)


def _record_idempotency(
    database: ProjectsDatabase,
    key: Optional[str],
    status_code: int,
    body: Any,
    headers: Optional[Dict[str, str]] = None,
) -> None:
    store = _idempotency_store(database)
    if store is None or not key:
        return
    serialized = body.model_dump(mode="json") if isinstance(body, BaseModel) else body
    store.put(key, status_code=status_code, body=serialized, headers=headers)


# --- Projects ---

@router.get("/projects", response_model=List[Project])
def get_projects(
    response: Response,
    if_none_match: Optional[str] = Header(default=None, alias="If-None-Match"),
    database: ProjectsDatabase = Depends(user_database),
):
    projects = database.get_projects()
    etag = _projects_etag(projects)
    if _etag_matches(if_none_match, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    response.headers["ETag"] = etag
    return projects


@router.get("/projects/{project_id}", response_model=Project)
def get_project(project_id: str, response: Response, database: ProjectsDatabase = Depends(user_database)):
    project = _handle(lambda: database.get_project(project_id))
    if isinstance(project, JSONResponse):
        return project
    _set_etag(response, project.revision)
    return project


@router.post("/projects")
def create_or_replace_projects(
    body: Union[ProjectCreate, List[Project]],
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    """Creates a single project (object body) or bulk-replaces all projects (list body, deprecated)."""
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    author = author_from_principal(principal)
    if isinstance(body, list):
        response.headers["Deprecation"] = "true"
        res = _handle(lambda: database.save_to_disk(body, author=author))
        if isinstance(res, JSONResponse):
            return res
        payload = {"status": "success", "count": len(database.get_projects())}
        _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, payload, {"Deprecation": "true"})
        return payload

    project = _handle(lambda: database.create_project(body, author=author))
    if isinstance(project, JSONResponse):
        return project
    response.status_code = status.HTTP_201_CREATED
    _set_etag(response, project.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_201_CREATED, project, {"ETag": f'"{project.revision}"'})
    return project


@router.patch("/projects/{project_id}", response_model=Project)
def patch_project(
    project_id: str,
    patch: ProjectPatch,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    project = _handle(
        lambda: database.update_project(
            project_id, patch, author=author_from_principal(principal), expected_revision=expected
        )
    )
    if isinstance(project, JSONResponse):
        return project
    _set_etag(response, project.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, project, {"ETag": f'"{project.revision}"'})
    return project


@router.delete("/projects/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    res = _handle(
        lambda: database.delete_project(
            project_id, author=author_from_principal(principal), expected_revision=expected
        )
    )
    if isinstance(res, JSONResponse):
        return res
    _record_idempotency(database, x_idempotency_key, status.HTTP_204_NO_CONTENT, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/move", response_model=Project)
def move_project(
    project_id: str,
    body: ProjectMoveRequest,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    project = _handle(
        lambda: database.move_project(
            project_id,
            before=body.before,
            status=body.status,
            author=author_from_principal(principal),
            expected_revision=expected,
        )
    )
    if isinstance(project, JSONResponse):
        return project
    _set_etag(response, project.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, project, {"ETag": f'"{project.revision}"'})
    return project


# --- Columns ---

@router.post("/projects/{project_id}/columns", response_model=Column, status_code=status.HTTP_201_CREATED)
def create_column(
    project_id: str,
    body: ColumnCreate,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    col = _handle(lambda: database.create_column(project_id, body, author=author_from_principal(principal)))
    if isinstance(col, JSONResponse):
        return col
    _record_idempotency(database, x_idempotency_key, status.HTTP_201_CREATED, col)
    return col


@router.patch("/projects/{project_id}/columns/{column_id}", response_model=Column)
def patch_column(
    project_id: str,
    column_id: str,
    patch: ColumnPatch,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    col = _handle(
        lambda: database.update_column(project_id, column_id, patch, author=author_from_principal(principal))
    )
    if isinstance(col, JSONResponse):
        return col
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, col)
    return col


@router.delete("/projects/{project_id}/columns/{column_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_column(
    project_id: str,
    column_id: str,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    res = _handle(lambda: database.delete_column(project_id, column_id, author=author_from_principal(principal)))
    if isinstance(res, JSONResponse):
        return res
    _record_idempotency(database, x_idempotency_key, status.HTTP_204_NO_CONTENT, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/columns/{column_id}/move", response_model=Column)
def move_column(
    project_id: str,
    column_id: str,
    body: ColumnMoveRequest,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    col = _handle(
        lambda: database.move_column(project_id, column_id, before=body.before, author=author_from_principal(principal))
    )
    if isinstance(col, JSONResponse):
        return col
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, col)
    return col


# --- Tasks ---

@router.post(
    "/projects/{project_id}/columns/{column_id}/tasks",
    response_model=Task,
    status_code=status.HTTP_201_CREATED,
)
def create_task(
    project_id: str,
    column_id: str,
    body: TaskCreate,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    res = _handle(
        lambda: database.create_task(project_id, column_id, body, author=author_from_principal(principal))
    )
    if isinstance(res, JSONResponse):
        return res
    project, task = res
    response.headers["X-Project-Status"] = project.status.value
    _set_etag(response, task.revision)
    _record_idempotency(
        database,
        x_idempotency_key,
        status.HTTP_201_CREATED,
        task,
        {"X-Project-Status": project.status.value, "ETag": f'"{task.revision}"'},
    )
    return task


@router.patch("/projects/{project_id}/tasks/{task_id}", response_model=Task)
def patch_task(
    project_id: str,
    task_id: int,
    patch: TaskPatch,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    task = _handle(
        lambda: database.update_task(
            project_id, task_id, patch, author=author_from_principal(principal), expected_revision=expected
        )
    )
    if isinstance(task, JSONResponse):
        return task
    _set_etag(response, task.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, task, {"ETag": f'"{task.revision}"'})
    return task


@router.delete("/projects/{project_id}/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_task(
    project_id: str,
    task_id: int,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    res = _handle(
        lambda: database.delete_task(
            project_id, task_id, author=author_from_principal(principal), expected_revision=expected
        )
    )
    if isinstance(res, JSONResponse):
        return res
    _record_idempotency(database, x_idempotency_key, status.HTTP_204_NO_CONTENT, None)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/projects/{project_id}/tasks/{task_id}/move", response_model=Task)
def move_task(
    project_id: str,
    task_id: int,
    body: TaskMoveRequest,
    response: Response,
    if_match: Optional[str] = Header(default=None, alias="If-Match"),
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    expected = _parse_if_match(if_match)
    res = _handle(
        lambda: database.move_task(
            project_id,
            task_id,
            body.column,
            before=body.before,
            author=author_from_principal(principal),
            expected_revision=expected,
        )
    )
    if isinstance(res, JSONResponse):
        return res
    project, task = res
    response.headers["X-Project-Status"] = project.status.value
    _set_etag(response, task.revision)
    _record_idempotency(
        database,
        x_idempotency_key,
        status.HTTP_200_OK,
        task,
        {"X-Project-Status": project.status.value, "ETag": f'"{task.revision}"'},
    )
    return task


@router.post("/projects/{project_id}/tasks/archive", response_model=Project)
def archive_tasks(
    project_id: str,
    body: ArchiveTasksRequest,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    res = _handle(
        lambda: database.archive_tasks(
            project_id,
            task_ids=body.task_ids,
            older_than_days=body.older_than_days,
            author=author_from_principal(principal),
        )
    )
    if isinstance(res, JSONResponse):
        return res
    project, _ = res
    _set_etag(response, project.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, project, {"ETag": f'"{project.revision}"'})
    return project


@router.post("/projects/{project_id}/tasks/{task_id}/restore", response_model=Task)
def restore_task(
    project_id: str,
    task_id: int,
    response: Response,
    x_idempotency_key: Optional[str] = Header(default=None, alias="X-Idempotency-Key"),
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    cached = _replay_cached(database, x_idempotency_key)
    if cached is not None:
        return cached
    res = _handle(
        lambda: database.restore_task(project_id, task_id, author=author_from_principal(principal))
    )
    if isinstance(res, JSONResponse):
        return res
    _, task = res
    _set_etag(response, task.revision)
    _record_idempotency(database, x_idempotency_key, status.HTTP_200_OK, task, {"ETag": f'"{task.revision}"'})
    return task
