from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status

from ..security import Principal, require_auth, sync_manager, user_database
from ..services.database import DatabaseError, ProjectsDatabase
from ..services.history import HistoryListResponse, HistoryRestoreResponse, author_from_principal
from ..services.mutations import NotFoundError

router = APIRouter(prefix="/api/history", dependencies=[Depends(require_auth)])


@router.get("", response_model=HistoryListResponse)
def list_history(
    limit: int = Query(default=50, ge=1, le=500),
    project_id: Optional[str] = Query(default=None),
    database: ProjectsDatabase = Depends(user_database),
):
    return HistoryListResponse(
        operations=database.history.list_operations(limit=limit, project_id=project_id),
        snapshots=database.history.list_snapshots(),
    )


@router.post("/operations/{op_id}/undo", response_model=HistoryRestoreResponse)
def undo_operation(
    op_id: str,
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    if sync_manager.is_offline_shadow(principal.user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="History undo is unavailable while the Shadow server is offline. Reconnect to the Main server first.",
        )
    try:
        entry, projects = database.undo_operation(op_id, author=author_from_principal(principal))
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
    except DatabaseError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e
    return HistoryRestoreResponse(entry=entry, projects=projects)


@router.post("/snapshots/{snapshot_id}/restore", response_model=HistoryRestoreResponse)
def restore_snapshot(
    snapshot_id: str,
    principal: Principal = Depends(require_auth),
    database: ProjectsDatabase = Depends(user_database),
):
    if sync_manager.is_offline_shadow(principal.user.id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Snapshot restore is unavailable while the Shadow server is offline. Reconnect to the Main server first.",
        )
    try:
        entry, projects = database.restore_snapshot(snapshot_id, author=author_from_principal(principal))
    except NotFoundError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except DatabaseError as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(e)) from e
    return HistoryRestoreResponse(entry=entry, projects=projects)
