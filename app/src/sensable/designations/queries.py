# SPDX-License-Identifier: Apache-2.0
"""The readings queries running periods are built from (``running.py``).

Readings are ordered by (ts, value): of two readings with the same ts, the higher is later.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import case, func, or_, select

from sensable.storage.repo import Storage
from sensable.storage.tables import readings


async def on_before(
    storage: Storage, device_id: str, prop: str, above: float, ts: datetime
) -> bool:
    """Whether the last reading strictly before ``ts`` was on (``value > above``)."""
    q = (
        select(readings.c.value)
        .where(
            readings.c.device_id == device_id,
            readings.c.property == prop,
            readings.c.ts < ts,
        )
        .order_by(readings.c.ts.desc(), readings.c.value.desc())
        .limit(1)
    )
    async with storage.engine.connect() as conn:
        v = (await conn.execute(q)).scalar()
    return v is not None and v > above


async def on_changes(
    storage: Storage, device_id: str, prop: str, above: float, start: datetime, end: datetime
) -> list[tuple[datetime, bool]]:
    """The first reading in ``[start, end)`` and every later one whose on/off state differs."""
    on = case((readings.c.value > above, 1), else_=0)
    order = (readings.c.ts, readings.c.value)
    inner = (
        select(
            readings.c.ts,
            readings.c.value,
            on.label("on"),
            func.lag(on).over(order_by=order).label("prev"),
        )
        .where(
            readings.c.device_id == device_id,
            readings.c.property == prop,
            readings.c.ts >= start,
            readings.c.ts < end,
        )
        .subquery()
    )
    q = (
        select(inner.c.ts, inner.c.on)
        .where(or_(inner.c.prev.is_(None), inner.c.on != inner.c.prev))
        .order_by(inner.c.ts, inner.c.value)
    )
    async with storage.engine.connect() as conn:
        return [(r.ts, bool(r.on)) for r in await conn.execute(q)]


async def first_off_from(
    storage: Storage, device_id: str, prop: str, above: float, ts: datetime
) -> datetime | None:
    """Timestamp of the first off reading (``value <= above``) at or after ``ts``."""
    q = (
        select(readings.c.ts)
        .where(
            readings.c.device_id == device_id,
            readings.c.property == prop,
            readings.c.ts >= ts,
            readings.c.value <= above,
        )
        .order_by(readings.c.ts, readings.c.value)
        .limit(1)
    )
    async with storage.engine.connect() as conn:
        return (await conn.execute(q)).scalar()


async def last_reading(
    storage: Storage, device_id: str, prop: str, before: datetime
) -> tuple[datetime, float] | None:
    """The last reading strictly before ``before``, as ``(ts, value)``."""
    q = (
        select(readings.c.ts, readings.c.value)
        .where(
            readings.c.device_id == device_id,
            readings.c.property == prop,
            readings.c.ts < before,
        )
        .order_by(readings.c.ts.desc(), readings.c.value.desc())
        .limit(1)
    )
    async with storage.engine.connect() as conn:
        row = (await conn.execute(q)).first()
    return (row.ts, row.value) if row else None
