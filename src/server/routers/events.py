import asyncio

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..security import Principal, require_auth
from ..services.events import event_bus, format_sse

KEEPALIVE_SECONDS = 25.0

router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])


@router.get("/events")
async def stream_events(request: Request, principal: Principal = Depends(require_auth)):
    """Server-Sent Events stream that notifies the user's clients when their projects change."""
    user_id = principal.user.id
    sub = event_bus.subscribe(user_id)
    _, queue = sub

    async def generator():
        try:
            yield ": connected\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=KEEPALIVE_SECONDS)
                    yield format_sse(msg["event"], msg["data"])
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            event_bus.unsubscribe(user_id, sub)

    return StreamingResponse(
        generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
