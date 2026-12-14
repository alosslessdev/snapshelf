"""In-process event hub feeding the realtime WebSocket.

publish() is called from worker threads (the scan pipeline runs in FastAPI's
threadpool), so deliveries hop onto each subscriber's own event loop with
call_soon_threadsafe.
"""
from __future__ import annotations

import asyncio
import itertools
from typing import Any

_MAX_QUEUE = 256


class Hub:
    def __init__(self) -> None:
        self._subs: dict[int, tuple[asyncio.AbstractEventLoop, asyncio.Queue]] = {}
        self._ids = itertools.count(1)

    def subscribe(self) -> tuple[asyncio.Queue, Any]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue(maxsize=_MAX_QUEUE)
        sub_id = next(self._ids)
        self._subs[sub_id] = (loop, queue)

        def unsubscribe() -> None:
            self._subs.pop(sub_id, None)

        return queue, unsubscribe

    def publish(self, event: dict[str, Any]) -> None:
        for loop, queue in list(self._subs.values()):
            try:
                loop.call_soon_threadsafe(self._offer, queue, event)
            except RuntimeError:
                # Subscriber's loop is gone; drop the subscription lazily.
                self._subs = {k: v for k, v in self._subs.items() if v[1] is not queue}

    @staticmethod
    def _offer(queue: asyncio.Queue, event: dict[str, Any]) -> None:
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            # Slow consumer: drop the oldest event and keep the newest state.
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                pass

    @property
    def subscriber_count(self) -> int:
        return len(self._subs)
