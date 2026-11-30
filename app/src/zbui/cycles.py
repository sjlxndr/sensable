# SPDX-License-Identifier: Apache-2.0
"""Running periods derived from readings against a threshold (docs/specs/chart-panel.md,
"Running periods")."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .storage.repo import Storage

STATE_WINDOW = timedelta(days=7)  # stale-after when neither the device nor the site sets one


@dataclass(frozen=True)
class Cycle:
    start: datetime
    end: datetime | None  # None: still running
    carried: bool = False  # already running at the window's start; began before it


def build(
    carried_on: bool, start: datetime, changes: Iterable[tuple[datetime, bool]]
) -> list[Cycle]:
    """Cycles from ordered ``(ts, on)`` readings, given the state in force at ``start``."""
    out: list[Cycle] = []
    state = carried_on
    opened: datetime | None = start if carried_on else None
    carried = carried_on
    for ts, on in changes:
        if on == state:
            continue
        state = on
        if on:
            opened, carried = ts, False
        else:
            assert opened is not None
            out.append(Cycle(opened, ts, carried))
            opened = None
    if opened is not None:
        out.append(Cycle(opened, None, carried))
    return out


def clip(
    cycles: Sequence[Cycle], start: datetime, end: datetime, now: datetime
) -> list[tuple[datetime, datetime, bool]]:
    """``(start, end, ongoing)`` for each cycle clipped to ``[start, min(end, now))``; a cycle
    clipped to nothing is left out."""
    stop = min(end, now)
    out = []
    for c in cycles:
        a, b = max(c.start, start), min(c.end or stop, stop)
        if b > a:
            out.append((a, b, c.end is None))
    return out


async def load(
    storage: Storage, device_id: str, prop: str, above: float, start: datetime, end: datetime
) -> list[Cycle]:
    """Cycles touching ``[start, end)``; a cycle still on at ``end`` gets its end from later data."""
    carried = await storage.on_before(device_id, prop, above, start)
    changes = await storage.on_changes(device_id, prop, above, start, end)
    cycles = build(carried, start, changes)
    if cycles and cycles[-1].end is None:
        cycles[-1] = replace(
            cycles[-1], end=await storage.first_off_from(device_id, prop, above, end)
        )
    return cycles


async def running(
    storage: Storage,
    device_id: str,
    prop: str,
    above: float,
    start: datetime,
    end: datetime,
    now: datetime,
    stale: timedelta,
) -> list[tuple[datetime, datetime, bool]]:
    """Running periods in ``[start, end)`` clipped as ``clip`` does. One with no ending reading
    ends at the device's last reading when that is older than ``stale``."""
    stop = min(end, now)
    if stop <= start:
        return []
    found = await load(storage, device_id, prop, above, start, stop)
    if found and found[-1].end is None:
        last = await storage.last_reading(device_id, prop, now)
        assert last is not None  # the reading that opened the period
        if now - last[0] > stale:
            found[-1] = replace(found[-1], end=last[0])
    return clip(found, start, end, now)
