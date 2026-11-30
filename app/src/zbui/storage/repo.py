# SPDX-License-Identifier: Apache-2.0
"""Persistence. The rest of the app depends only on ``Storage``, not on a SQL dialect."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, case, delete, event, func, insert, or_, select, text, update
from sqlalchemy.engine import Row
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from ..catalog import placeholder_id
from . import migrate
from .tables import (
    alert_events,
    alert_state,
    audit_log,
    device_locations,
    device_settings,
    devices,
    kv,
    locations,
    messages,
    panels,
    push_subscriptions,
    readings,
    readings_hourly,
    users,
)

log = logging.getLogger(__name__)

ROLLUP_KEY = "rollup_watermark"
LOCATIONS_SOURCE_KEY = "locations.source"
DEVICE_SETTINGS_SOURCE_KEY = "device_settings.source"


def utcnow() -> datetime:
    return datetime.now(UTC)


def hour_floor(ts: datetime) -> datetime:
    return ts.replace(minute=0, second=0, microsecond=0)


@dataclass(slots=True)
class Point:
    ts: datetime
    value: float | None = None
    min: float | None = None
    max: float | None = None
    count: int | None = None


class Storage:
    def __init__(self, engine: AsyncEngine) -> None:
        self.engine = engine
        self.dialect = engine.dialect.name
        self.timescale = False

    # ---------------------------------------------------------------- lifecycle
    @classmethod
    async def open(cls, url: str) -> Storage:
        engine = create_async_engine(url, pool_pre_ping=True)
        if engine.dialect.name == "sqlite":

            @event.listens_for(engine.sync_engine, "connect")
            def _pragmas(dbapi_conn: Any, _rec: Any) -> None:
                cur = dbapi_conn.cursor()
                # WAL lets the API read while ingest writes; busy_timeout avoids "database locked".
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA synchronous=NORMAL")
                cur.execute("PRAGMA busy_timeout=5000")
                cur.close()

        store = cls(engine)
        await migrate.upgrade(engine)
        if store.dialect == "postgresql":
            async with engine.connect() as conn:
                row = (
                    await conn.execute(
                        text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
                    )
                ).first()
                store.timescale = row is not None
        log.info("storage ready", extra={"dialect": store.dialect, "timescale": store.timescale})
        return store

    async def close(self) -> None:
        await self.engine.dispose()

    async def ping(self) -> bool:
        try:
            async with self.engine.connect() as conn:
                await conn.execute(select(1))
            return True
        except Exception:
            log.exception("database ping failed")
            return False

    # ---------------------------------------------------------------- devices
    async def list_devices(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(devices))).mappings().all()
        return [dict(r) for r in rows]

    async def upsert_device(self, conn: AsyncConnection, row: dict[str, Any]) -> None:
        existing = (
            await conn.execute(select(devices.c.id).where(devices.c.id == row["id"]))
        ).first()
        if existing:
            await conn.execute(update(devices).where(devices.c.id == row["id"]).values(**row))
        else:
            await conn.execute(insert(devices).values(created_at=utcnow(), **row))

    async def sync_catalog(self, catalog: Sequence[dict[str, Any]]) -> None:
        """Apply the device list from ``bridge/devices``.

        Placeholder rows (``name:<friendly>``) created before the catalog arrived are merged
        into the real IEEE-keyed device so no history is lost.
        """
        async with self.engine.begin() as conn:
            ids = [d["id"] for d in catalog]
            for d in catalog:
                await self.upsert_device(conn, {**d, "in_catalog": True})
                placeholder = placeholder_id(d["friendly_name"])
                if (
                    await conn.execute(select(devices.c.id).where(devices.c.id == placeholder))
                ).first():
                    for tbl in (messages, readings, alert_events):
                        await conn.execute(
                            update(tbl)
                            .where(tbl.c.device_id == placeholder)
                            .values(device_id=d["id"])
                        )
                    # Hourly rows and alert state are cheap to rebuild; drop rather than merge.
                    await conn.execute(
                        delete(readings_hourly).where(readings_hourly.c.device_id == placeholder)
                    )
                    await conn.execute(
                        delete(alert_state).where(alert_state.c.device_id == placeholder)
                    )
                    await conn.execute(delete(devices).where(devices.c.id == placeholder))
            await conn.execute(
                update(devices)
                .where(and_(devices.c.id.not_in(ids), devices.c.in_catalog.is_(True)))
                .values(in_catalog=False)
            )

    async def record_state(
        self,
        device_id: str,
        friendly_name: str,
        ts: datetime,
        payload: dict[str, Any],
        values: Iterable[tuple[str, float]],
        merged_state: dict[str, Any],
    ) -> None:
        async with self.engine.begin() as conn:
            res = await conn.execute(
                update(devices)
                .where(devices.c.id == device_id)
                .values(last_seen=ts, last_state=merged_state)
            )
            if res.rowcount == 0:
                await conn.execute(
                    insert(devices).values(
                        id=device_id,
                        friendly_name=friendly_name,
                        properties={},
                        last_seen=ts,
                        last_state=merged_state,
                        in_catalog=False,
                        created_at=utcnow(),
                    )
                )
            await conn.execute(insert(messages).values(device_id=device_id, ts=ts, payload=payload))
            rows = [
                {"device_id": device_id, "property": p, "ts": ts, "value": v} for p, v in values
            ]
            if rows:
                await conn.execute(insert(readings), rows)

    async def set_availability(self, device_id: str, state: str, ts: datetime) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(devices)
                .where(devices.c.id == device_id)
                .values(availability=state, availability_at=ts)
            )

    async def last_message(self, device_id: str) -> dict[str, Any] | None:
        async with self.engine.connect() as conn:
            row = (
                (
                    await conn.execute(
                        select(messages.c.ts, messages.c.payload)
                        .where(messages.c.device_id == device_id)
                        .order_by(messages.c.ts.desc())
                        .limit(1)
                    )
                )
                .mappings()
                .first()
            )
        return dict(row) if row else None

    async def list_messages(
        self, device_id: str, limit: int, before: datetime | None
    ) -> list[dict[str, Any]]:
        q = select(messages.c.id, messages.c.ts, messages.c.payload).where(
            messages.c.device_id == device_id
        )
        if before:
            q = q.where(messages.c.ts < before)
        q = q.order_by(messages.c.ts.desc()).limit(limit)
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    # ---------------------------------------------------------------- readings
    async def readings_raw(
        self, device_id: str, prop: str, start: datetime, end: datetime, limit: int
    ) -> list[Point]:
        q = (
            select(readings.c.ts, readings.c.value)
            .where(
                readings.c.device_id == device_id,
                readings.c.property == prop,
                readings.c.ts >= start,
                readings.c.ts < end,
            )
            .order_by(readings.c.ts)
            .limit(limit)
        )
        async with self.engine.connect() as conn:
            return [Point(ts=r.ts, value=r.value) for r in await conn.execute(q)]

    async def readings_hourly(
        self, device_id: str, prop: str, start: datetime, end: datetime
    ) -> list[Point]:
        """Hourly min/max/avg. Completed hours come from the rollup table; the rest is live."""
        watermark = await self._get_kv(ROLLUP_KEY)
        wm = datetime.fromisoformat(watermark) if watermark else start
        out: list[Point] = []
        async with self.engine.connect() as conn:
            q = (
                select(readings_hourly)
                .where(
                    readings_hourly.c.device_id == device_id,
                    readings_hourly.c.property == prop,
                    readings_hourly.c.bucket >= hour_floor(start),
                    readings_hourly.c.bucket < min(end, wm),
                )
                .order_by(readings_hourly.c.bucket)
            )
            for r in (await conn.execute(q)).mappings():
                out.append(
                    Point(
                        ts=r["bucket"],
                        value=r["sum"] / r["count"],
                        min=r["min"],
                        max=r["max"],
                        count=r["count"],
                    )
                )
        if end > wm:
            raw = await self.readings_raw(device_id, prop, max(start, wm), end, 1_000_000)
            buckets: dict[datetime, list[float]] = {}
            for p in raw:
                if p.value is not None:
                    buckets.setdefault(hour_floor(p.ts), []).append(p.value)
            for b, vals in sorted(buckets.items()):
                out.append(
                    Point(
                        ts=b,
                        value=sum(vals) / len(vals),
                        min=min(vals),
                        max=max(vals),
                        count=len(vals),
                    )
                )
        return out

    # ------------------------------------------------------- running periods (cycles.py)
    # Readings are ordered by (ts, value): of two readings with the same ts, the higher is later.
    async def on_before(self, device_id: str, prop: str, above: float, ts: datetime) -> bool:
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
        async with self.engine.connect() as conn:
            v = (await conn.execute(q)).scalar()
        return v is not None and v > above

    async def on_changes(
        self, device_id: str, prop: str, above: float, start: datetime, end: datetime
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
        async with self.engine.connect() as conn:
            return [(r.ts, bool(r.on)) for r in await conn.execute(q)]

    async def first_off_from(
        self, device_id: str, prop: str, above: float, ts: datetime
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
        async with self.engine.connect() as conn:
            return (await conn.execute(q)).scalar()

    async def last_reading(
        self, device_id: str, prop: str, before: datetime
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
        async with self.engine.connect() as conn:
            row = (await conn.execute(q)).first()
        return (row.ts, row.value) if row else None

    async def latest_values(self, device_id: str) -> dict[str, tuple[datetime, float]]:
        sub = (
            select(readings.c.property, func.max(readings.c.ts).label("ts"))
            .where(readings.c.device_id == device_id)
            .group_by(readings.c.property)
            .subquery()
        )
        q = (
            select(readings.c.property, readings.c.ts, readings.c.value)
            .join(sub, and_(readings.c.property == sub.c.property, readings.c.ts == sub.c.ts))
            .where(readings.c.device_id == device_id)
        )
        async with self.engine.connect() as conn:
            return {r.property: (r.ts, r.value) for r in await conn.execute(q)}

    async def rollup(self, now: datetime | None = None) -> int:
        """Aggregate completed hours into ``readings_hourly``. Idempotent."""
        now = now or utcnow()
        target = hour_floor(now)
        wm_raw = await self._get_kv(ROLLUP_KEY)
        async with self.engine.begin() as conn:
            if wm_raw:
                wm = datetime.fromisoformat(wm_raw)
            else:
                first = (await conn.execute(select(func.min(readings.c.ts)))).scalar()
                if first is None:
                    return 0
                wm = hour_floor(first)
            if wm >= target:
                return 0
            agg = (
                select(
                    readings.c.device_id,
                    readings.c.property,
                    func.min(readings.c.value).label("min"),
                    func.max(readings.c.value).label("max"),
                    func.sum(readings.c.value).label("sum"),
                    func.count().label("count"),
                )
                .where(readings.c.ts >= wm, readings.c.ts < target)
                .group_by(readings.c.device_id, readings.c.property)
            )
            # Group per hour in Python: keeps the SQL portable across SQLite and Postgres.
            hours = 0
            h = wm
            while h < target:
                nxt = h + timedelta(hours=1)
                rows = (
                    (
                        await conn.execute(agg.where(readings.c.ts >= h, readings.c.ts < nxt))
                    ).mappings()
                ).all()
                if rows:
                    await conn.execute(delete(readings_hourly).where(readings_hourly.c.bucket == h))
                    await conn.execute(
                        insert(readings_hourly),
                        [
                            {
                                "device_id": r["device_id"],
                                "property": r["property"],
                                "bucket": h,
                                "min": r["min"],
                                "max": r["max"],
                                "sum": r["sum"],
                                "count": r["count"],
                            }
                            for r in rows
                        ],
                    )
                hours += 1
                h = nxt
            await self._set_kv(conn, ROLLUP_KEY, target.isoformat())
        return hours

    async def prune(
        self, raw_messages: timedelta, readings_keep: timedelta, now: datetime | None = None
    ) -> None:
        now = now or utcnow()
        async with self.engine.begin() as conn:
            await conn.execute(delete(messages).where(messages.c.ts < now - raw_messages))
            # Only prune readings that have already been rolled up.
            wm_raw = await self._get_kv(ROLLUP_KEY, conn)
            if wm_raw:
                cutoff = min(now - readings_keep, datetime.fromisoformat(wm_raw))
                await conn.execute(delete(readings).where(readings.c.ts < cutoff))

    # ---------------------------------------------------------------- kv
    async def _get_kv(self, key: str, conn: AsyncConnection | None = None) -> Any:
        q = select(kv.c.value).where(kv.c.key == key)
        if conn is not None:
            return (await conn.execute(q)).scalar()
        async with self.engine.connect() as c:
            return (await c.execute(q)).scalar()

    async def _set_kv(self, conn: AsyncConnection, key: str, value: Any) -> None:
        await conn.execute(delete(kv).where(kv.c.key == key))
        await conn.execute(insert(kv).values(key=key, value=value))

    # ---------------------------------------------------------------- locations (ADR-0017)
    async def locations_in_database(self) -> bool:
        return await self._get_kv(LOCATIONS_SOURCE_KEY) == "database"

    async def load_locations(self) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Locations in order, and device id -> location id."""
        async with self.engine.connect() as conn:
            locs = (await conn.execute(select(locations).order_by(locations.c.position))).mappings()
            rows = [{"id": r["id"], "name": r["name"], "parent": r["parent"]} for r in locs]
            assign = {
                r["device_id"]: r["location_id"]
                for r in (await conn.execute(select(device_locations))).mappings()
            }
        return rows, assign

    async def save_locations(
        self, locs: Sequence[dict[str, Any]], assign: dict[str, str], *, switch: bool = False
    ) -> None:
        """Replace both tables in one transaction; ``switch`` also records the database as source."""
        async with self.engine.begin() as conn:
            await conn.execute(delete(device_locations))
            await conn.execute(delete(locations))
            if locs:
                await conn.execute(
                    insert(locations),
                    [
                        {"id": x["id"], "name": x["name"], "parent": x["parent"], "position": i}
                        for i, x in enumerate(locs)
                    ],
                )
            if assign:
                await conn.execute(
                    insert(device_locations),
                    [{"device_id": d, "location_id": loc} for d, loc in assign.items()],
                )
            if switch:
                await self._set_kv(conn, LOCATIONS_SOURCE_KEY, "database")

    # ---------------------------------------------------------------- device settings
    async def device_settings_in_database(self) -> bool:
        return await self._get_kv(DEVICE_SETTINGS_SOURCE_KEY) == "database"

    async def load_device_settings(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(select(device_settings))).mappings()]

    async def save_device_settings(
        self,
        rows: Sequence[dict[str, Any]],
        *,
        panel_rows: Sequence[dict[str, Any]] | None = None,
        switch: bool = False,
    ) -> None:
        """Upsert ``rows`` in one transaction, replacing every panel when ``panel_rows`` is given;
        ``switch`` also records the database as source."""
        async with self.engine.begin() as conn:
            for row in rows:
                await conn.execute(
                    delete(device_settings).where(device_settings.c.device_id == row["device_id"])
                )
            if rows:
                await conn.execute(insert(device_settings), list(rows))
            if panel_rows is not None:
                await self._replace_panels(conn, panel_rows)
            if switch:
                await self._set_kv(conn, DEVICE_SETTINGS_SOURCE_KEY, "database")

    # ---------------------------------------------------------------- panels
    async def load_panels(self) -> list[dict[str, Any]]:
        q = select(panels).order_by(panels.c.position, panels.c.id)
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(q)).mappings()]

    async def save_panels(self, rows: Sequence[dict[str, Any]]) -> None:
        """Replace every panel in one transaction."""
        async with self.engine.begin() as conn:
            await self._replace_panels(conn, rows)

    async def _replace_panels(self, conn: AsyncConnection, rows: Sequence[dict[str, Any]]) -> None:
        await conn.execute(delete(panels))
        if rows:
            await conn.execute(insert(panels), list(rows))

    # ---------------------------------------------------------------- alerts
    async def load_alert_states(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(select(alert_state))).mappings()]

    async def save_alert_state(self, row: dict[str, Any]) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(alert_state).where(alert_state.c.key == row["key"]))
            await conn.execute(insert(alert_state).values(**row))

    async def add_alert_event(self, row: dict[str, Any]) -> int:
        async with self.engine.begin() as conn:
            res = await conn.execute(insert(alert_events).values(**row))
            return int(res.inserted_primary_key[0])  # type: ignore[index]

    async def list_alert_events(
        self, limit: int, before_id: int | None, device_id: str | None
    ) -> list[dict[str, Any]]:
        q = select(alert_events)
        if before_id:
            q = q.where(alert_events.c.id < before_id)
        if device_id:
            q = q.where(alert_events.c.device_id == device_id)
        q = q.order_by(alert_events.c.id.desc()).limit(limit)
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(q)).mappings()]

    # ---------------------------------------------------------------- users
    async def ensure_user(self, email: str, subject: str | None) -> dict[str, Any]:
        """Get or create the user row. Safe under concurrent first requests from one browser."""
        email_l = email.lower()
        now = utcnow()
        q = select(users).where(users.c.email == email_l)
        async with self.engine.begin() as conn:
            row = (await conn.execute(q)).mappings().first()
            if row is not None:
                if row["last_seen_at"] is None or now - row["last_seen_at"] > timedelta(minutes=5):
                    await conn.execute(
                        update(users)
                        .where(users.c.id == row["id"])
                        .values(last_seen_at=now, subject=subject or row["subject"])
                    )
                return dict(row)
        try:
            async with self.engine.begin() as conn:
                await conn.execute(
                    insert(users).values(
                        id=str(uuid.uuid4()),
                        email=email_l,
                        subject=subject,
                        prefs={},
                        created_at=now,
                        last_seen_at=now,
                    )
                )
        except IntegrityError:
            pass  # a parallel request created it first
        async with self.engine.connect() as conn:
            return dict((await conn.execute(q)).mappings().one())

    async def set_prefs(self, user_id: str, prefs: dict[str, Any]) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(update(users).where(users.c.id == user_id).values(prefs=prefs))

    async def list_users(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(select(users))).mappings()]

    # ---------------------------------------------------------------- push
    async def add_push_subscription(
        self, user_id: str, endpoint: str, p256dh: str, auth: str, user_agent: str | None
    ) -> dict[str, Any]:
        async with self.engine.begin() as conn:
            # An endpoint belongs to one browser; re-subscribing moves it to the current user.
            await conn.execute(
                delete(push_subscriptions).where(push_subscriptions.c.endpoint == endpoint)
            )
            row = {
                "id": str(uuid.uuid4()),
                "user_id": user_id,
                "endpoint": endpoint,
                "p256dh": p256dh,
                "auth": auth,
                "user_agent": user_agent,
                "created_at": utcnow(),
            }
            await conn.execute(insert(push_subscriptions).values(**row))
        return row

    async def list_push_subscriptions(self, user_id: str | None = None) -> list[dict[str, Any]]:
        q = select(push_subscriptions)
        if user_id:
            q = q.where(push_subscriptions.c.user_id == user_id)
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(q)).mappings()]

    async def delete_push_subscription(self, sub_id: str, user_id: str | None = None) -> bool:
        q = delete(push_subscriptions).where(push_subscriptions.c.id == sub_id)
        if user_id:
            q = q.where(push_subscriptions.c.user_id == user_id)
        async with self.engine.begin() as conn:
            return (await conn.execute(q)).rowcount > 0

    async def touch_push_subscription(self, sub_id: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(push_subscriptions)
                .where(push_subscriptions.c.id == sub_id)
                .values(last_success_at=utcnow())
            )

    # ---------------------------------------------------------------- audit
    async def audit(
        self, actor: str, action: str, target: str | None, detail: dict[str, Any] | None = None
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                insert(audit_log).values(
                    ts=utcnow(), actor=actor, action=action, target=target, detail=detail
                )
            )


def row_dict(row: Row[Any]) -> dict[str, Any]:
    return dict(row._mapping)
