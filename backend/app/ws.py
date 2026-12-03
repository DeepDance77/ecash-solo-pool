"""WebSocket-Verteiler (Phase 11d), unabhaengig vom Web-Framework.

Jeder Client hat eine kleine Warteschlange. Ist sie voll, wird der AELTESTE Eintrag verworfen: ein langsamer
Browser darf weder den Speicher fuellen noch andere Clients oder den Mining-Pfad bremsen."""
from __future__ import annotations

import asyncio
import itertools
import logging
from typing import Any, Awaitable, Callable

log = logging.getLogger("xecpool.ws")


class Subscription:
    def __init__(self, hub: "Hub", sid: int, topics: set[str] | None, maxsize: int):
        self.hub, self.id, self.topics = hub, sid, topics
        self.queue: asyncio.Queue = asyncio.Queue(maxsize=maxsize)
        self.dropped = 0

    def wants(self, topic: str) -> bool:
        return self.topics is None or topic in self.topics

    def push(self, message: dict) -> None:
        if self.queue.full():
            try:
                self.queue.get_nowait()
                self.dropped += 1
            except asyncio.QueueEmpty:
                pass
        self.queue.put_nowait(message)

    async def get(self) -> dict:
        return await self.queue.get()

    def close(self) -> None:
        self.hub.unsubscribe(self)


class Hub:
    def __init__(self, *, max_clients: int = 20, queue_size: int = 100):
        self.max_clients, self.queue_size = max_clients, queue_size
        self._subs: dict[int, Subscription] = {}
        self._ids = itertools.count(1)
        self.published = 0

    def subscribe(self, topics: set[str] | None = None) -> Subscription | None:
        if len(self._subs) >= self.max_clients:
            return None
        sub = Subscription(self, next(self._ids), topics, self.queue_size)
        self._subs[sub.id] = sub
        return sub

    def unsubscribe(self, sub: Subscription) -> None:
        self._subs.pop(sub.id, None)

    def publish(self, topic: str, data: Any) -> int:
        """Nicht blockierend. Liefert die Zahl der erreichten Clients."""
        msg = {"topic": topic, "data": data}
        n = 0
        for sub in list(self._subs.values()):
            if sub.wants(topic):
                sub.push(msg)
                n += 1
        self.published += 1
        return n

    @property
    def clients(self) -> int:
        return len(self._subs)


class Publisher:
    """Veroeffentlicht regelmaessig eine Uebersicht, aber nur wenn jemand zuhoert."""

    def __init__(self, hub: Hub, snapshot: Callable[[], Awaitable[dict]], interval: float = 2.0):
        self.hub, self.snapshot, self.interval = hub, snapshot, interval
        self._task: asyncio.Task | None = None

    async def tick(self) -> None:
        if self.hub.clients:
            self.hub.publish("overview", await self.snapshot())

    async def _loop(self) -> None:
        while True:
            await asyncio.sleep(self.interval)
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                log.exception("overview snapshot failed")

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
