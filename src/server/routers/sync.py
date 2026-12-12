"""REST endpoints exposing Shadow sync status, manual trigger, and conflict resolution."""

from typing import List

from fastapi import APIRouter, Depends, HTTPException, status

from ..security import Principal, require_auth, sync_manager
from ..services.sync import ConflictResolveRequest, SyncConflictRecord, SyncStateSnapshot

router = APIRouter(prefix="/api/sync", dependencies=[Depends(require_auth)])


@router.get("/status", response_model=SyncStateSnapshot)
def get_sync_status(principal: Principal = Depends(require_auth)):
    return sync_manager.get_engine(principal.user.id).get_status()


@router.post("/now", response_model=SyncStateSnapshot)
def trigger_sync(principal: Principal = Depends(require_auth)):
    engine = sync_manager.get_engine(principal.user.id)
    if not engine.is_linked():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Shadow sync is not configured for this user.",
        )
    return engine.sync_once()


@router.get("/conflicts", response_model=List[SyncConflictRecord])
def list_sync_conflicts(principal: Principal = Depends(require_auth)):
    return sync_manager.get_engine(principal.user.id).store.list_conflicts()


@router.post("/conflicts/{conflict_id}/resolve", response_model=SyncStateSnapshot)
def resolve_sync_conflict(
    conflict_id: str,
    body: ConflictResolveRequest,
    principal: Principal = Depends(require_auth),
):
    engine = sync_manager.get_engine(principal.user.id)
    try:
        return engine.resolve_conflict(conflict_id, body.resolution)
    except KeyError as e:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e)) from e
