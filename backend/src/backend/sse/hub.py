from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from uuid import UUID


@dataclass(frozen=True, slots=True)
class _Subscriber:
    loop: asyncio.AbstractEventLoop
    queue: asyncio.Queue[dict]


class AlertSseHub:
    """In-process store-scoped SSE pub/sub hub safe across sync worker threads."""

    def __init__(self, max_queue_size: int = 64) -> None:
        self._max_queue_size = max(1, max_queue_size)
        self._lock = threading.Lock()
        self._subscribers: dict[UUID, list[_Subscriber]] = {}

    def subscribe(self, store_id: UUID) -> asyncio.Queue[dict]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=self._max_queue_size)
        sub = _Subscriber(loop=loop, queue=queue)
        with self._lock:
            self._subscribers.setdefault(store_id, []).append(sub)
        return queue

    def unsubscribe(self, store_id: UUID, queue: asyncio.Queue[dict]) -> None:
        with self._lock:
            subs = self._subscribers.get(store_id)
            if not subs:
                return
            remaining = [s for s in subs if s.queue is not queue]
            if remaining:
                self._subscribers[store_id] = remaining
            else:
                self._subscribers.pop(store_id, None)

    def subscriber_count(self, store_id: UUID | None = None) -> int:
        with self._lock:
            if store_id is not None:
                return len(self._subscribers.get(store_id, ()))
            return sum(len(v) for v in self._subscribers.values())

    @staticmethod
    def _enqueue_drop_oldest(queue: asyncio.Queue[dict], item: dict) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def publish(self, store_id: UUID, event_name: str, data: dict) -> int:
        with self._lock:
            subs = list(self._subscribers.get(store_id, ()))
        message = {"event": event_name, "data": data}
        delivered = 0
        for sub in subs:
            if sub.loop.is_closed():
                continue
            try:
                sub.loop.call_soon_threadsafe(self._enqueue_drop_oldest, sub.queue, message)
                delivered += 1
            except RuntimeError:
                continue
        return delivered


alert_sse_hub = AlertSseHub()
