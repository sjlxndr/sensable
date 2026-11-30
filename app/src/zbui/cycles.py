# SPDX-License-Identifier: Apache-2.0
"""On/off cycles derived from readings against a threshold (docs/specs/heater-cycles.md)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from .storage.repo import Point, Storage


@dataclass(frozen=True)
class Cycle:
    start: datetime
    end: datetime | None  # None: still on
    carried: bool = False  # already on at the window's start; began before it


@dataclass(frozen=True)
class Summary:
    starts: int
    completed: int
    avg_on_seconds: float | None
    on_seconds: float
    intervals: list[tuple[datetime, datetime, bool]]  # (start, end, still on now)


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


def summarize(cycles: Sequence[Cycle], start: datetime, end: datetime, now: datetime) -> Summary:
    """Cycles belong to the window they started in; on-time is clipped to the window and now."""
    stop = min(end, now)
    own = [c for c in cycles if not c.carried and start <= c.start < end]
    lengths = [(c.end - c.start).total_seconds() for c in own if c.end is not None]
    intervals = []
    for c in cycles:
        a, b = max(c.start, start), min(c.end or stop, stop)
        if b > a:
            intervals.append((a, b, c.end is None))
    return Summary(
        starts=len(own),
        completed=len(lengths),
        avg_on_seconds=sum(lengths) / len(lengths) if lengths else None,
        on_seconds=sum((b - a).total_seconds() for a, b, _ in intervals),
        intervals=intervals,
    )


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


def local_days(tz: ZoneInfo, now: datetime, days: int) -> list[tuple[date, datetime, datetime]]:
    """The last ``days`` calendar days in ``tz`` ending today, as ``(date, start, end)`` in UTC."""
    today = now.astimezone(tz).date()
    out = []
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        a = datetime.combine(d, time(), tz).astimezone(UTC)
        b = datetime.combine(d + timedelta(days=1), time(), tz).astimezone(UTC)
        out.append((d, a, b))
    return out


def day_stats(
    hours: Sequence[Point], start: datetime, end: datetime
) -> tuple[float | None, float | None, float | None]:
    """Min, count-weighted mean and max of the hourly points in ``[start, end)``."""
    lo: float | None = None
    hi: float | None = None
    total, n = 0.0, 0
    for p in hours:
        if not start <= p.ts < end:
            continue
        assert p.min is not None and p.max is not None and p.value is not None and p.count
        lo = p.min if lo is None else min(lo, p.min)
        hi = p.max if hi is None else max(hi, p.max)
        total += p.value * p.count
        n += p.count
    return lo, (total / n if n else None), hi


STATE_WINDOW = timedelta(days=7)


async def state_now(
    storage: Storage, device_id: str, prop: str, above: float, now: datetime, stale: timedelta
) -> tuple[bool | None, datetime | None]:
    """``(on, since)``: whether the latest reading counts as on, None when none is within
    ``stale``; and when that state began, None when it has not changed in the last 7 days."""
    last = await storage.last_reading(device_id, prop, now)
    if last is None or now - last[0] > stale:
        return None, None
    start = now - STATE_WINDOW
    state = await storage.on_before(device_id, prop, above, start)
    since = None
    for ts, on in await storage.on_changes(device_id, prop, above, start, now):
        if on != state:
            state, since = on, ts
    return last[1] > above, since
