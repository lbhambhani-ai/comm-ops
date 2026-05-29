from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from pipeline.models import RunLog


class LogBus:
    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[RunLog]] = set()

    async def publish(self, log: RunLog) -> None:
        stale: list[asyncio.Queue[RunLog]] = []
        for queue in self._subscribers:
            try:
                queue.put_nowait(log)
            except asyncio.QueueFull:
                stale.append(queue)
        for queue in stale:
            self._subscribers.discard(queue)

    async def stream(self, run_id: str | None = None, level: str | None = None) -> AsyncIterator[RunLog]:
        queue: asyncio.Queue[RunLog] = asyncio.Queue(maxsize=250)
        self._subscribers.add(queue)
        try:
            while True:
                log = await queue.get()
                if run_id and log.run_id != run_id:
                    continue
                if level and log.level != level:
                    continue
                yield log
        finally:
            self._subscribers.discard(queue)


log_bus = LogBus()
