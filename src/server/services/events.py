import asyncio
import json
import threading
import time
from typing import Any, Dict, Optional, Set, Tuple


class EventBus:
    """Thread-safe per-user pub/sub for Server-Sent Events (SSE).

    Sync FastAPI endpoints call `publish()` from worker threads; async SSE
    streams consume from per-connection `asyncio.Queue`s on their event loop.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        # user_id -> set of (event_loop, queue)
        self._subscribers: Dict[str, Set[Tuple[asyncio.AbstractEventLoop, asyncio.Queue]]] = {}

    def subscribe(self, user_id: str) -> Tuple[asyncio.AbstractEventLoop, asyncio.Queue]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=32)
        with self._lock:
            self._subscribers.setdefault(user_id, set()).add((loop, queue))
        return loop, queue

    def unsubscribe(self, user_id: str, sub: Tuple[asyncio.AbstractEventLoop, asyncio.Queue]) -> None:
        with self._lock:
            subs = self._subscribers.get(user_id)
            if subs:
                subs.discard(sub)
                if not subs:
                    self._subscribers.pop(user_id, None)

    def publish(self, user_id: str, event: str, data: Optional[Dict[str, Any]] = None) -> None:
        payload = {"event": event, "data": data or {"ts": int(time.time() * 1000)}}
        with self._lock:
            targets = list(self._subscribers.get(user_id, ()))
        for loop, queue in targets:
            if loop.is_closed():
                continue
            loop.call_soon_threadsafe(self._enqueue_nowait, queue, payload)

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue, payload: Dict[str, Any]) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(payload)
        except asyncio.QueueFull:
            pass


def format_sse(event: str, data: Dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


event_bus = EventBus()
