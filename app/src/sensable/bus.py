# SPDX-License-Identifier: Apache-2.0
"""Tiny in-process pub/sub used to fan live updates out to SSE clients."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from typing import Any


class Bus:
    def __init__(self, maxsize: int = 256) -> None:
        self._subs: set[asyncio.Queue[dict[str, Any]]] = set()
        self._maxsize = maxsize
        self._closed = asyncio.Event()

    def publish(self, event: str, data: dict[str, Any]) -> None:
        if self._closed.is_set():  # demoting: no new events, streams are ending
            return
        msg = {"event": event, "data": data}
        for q in list(self._subs):
            with contextlib.suppress(asyncio.QueueFull):  # slow client: drop, it will resync
                q.put_nowait(msg)

    @contextlib.asynccontextmanager
    async def subscribe(self) -> AsyncIterator[asyncio.Queue[dict[str, Any]]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(self._maxsize)
        self._subs.add(q)
        try:
            yield q
        finally:
            self._subs.discard(q)

    def close(self) -> None:
        """End every `/api/v1/events` stream at once on a demotion. The stream loop waits on this
        alongside its queue, so a held stream ends immediately rather than on its next 15 s
        keepalive, which is what lets a demotion settle `parked` promptly
        (docs/specs/blue-green-standup.md). A stream that subscribes after `close()` sees the event
        already set and ends on its first wait, so a request that opened one just after the role
        flip cannot hold the drain open. A `Bus` is built fresh per promotion, so a re-promoted
        color starts with an open bus."""
        self._closed.set()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    async def wait_closed(self) -> None:
        await self._closed.wait()

    @property
    def subscribers(self) -> int:
        return len(self._subs)
