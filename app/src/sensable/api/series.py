# SPDX-License-Identifier: Apache-2.0
"""The resolution that answers a line's readings in a window, for the readings route's ``auto``
and the chart kind (docs/specs/pruned-raw-window.md)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal

from ..storage.repo import Point, Storage

RAW_WINDOW = timedelta(days=2)

Resolution = Literal["raw", "hour"]


async def auto(
    storage: Storage, device_id: str, prop: str, start: datetime, end: datetime, limit: int
) -> tuple[Resolution, list[Point]]:
    """Raw readings for a window of up to 2 days, unless it holds more than ``limit`` of them or
    some were pruned; hourly otherwise."""
    if end - start <= RAW_WINDOW:
        pts = await storage.readings_raw(device_id, prop, start, end, limit + 1)
        first = pts[0].ts if pts else None
        if len(pts) <= limit and not await storage.raw_pruned(device_id, prop, start, end, first):
            return "raw", pts
    return "hour", await storage.readings_hourly(device_id, prop, start, end)
