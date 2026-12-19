# SPDX-License-Identifier: Apache-2.0
"""Persistence. The rest of the app depends only on ``Storage``, not on a SQL dialect."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import (
    ColumnElement,
    Table,
    and_,
    delete,
    event,
    func,
    insert,
    literal_column,
    select,
    text,
    update,
)
from sqlalchemy.engine import Row
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from . import migrate
from .tables import (
    alert_events,
    alert_rules,
    alert_state,
    audit_log,
    automation_events,
    automation_outputs,
    automation_rules,
    device_alerts,
    device_kinds,
    device_locations,
    device_settings,
    devices,
    kv,
    locations,
    messages,
    panels,
    property_overrides,
    push_subscriptions,
    readings,
    readings_hourly,
    remote_settings,
    site_icons,
    user_roles,
    users,
)

log = logging.getLogger(__name__)

# Seconds to wait before each retry while the database is not reachable yet (a minute in all), and
# the most one connection attempt may take, so that across its eight attempts the open fails within
# about two and a half minutes. At first start the container's restart policy then takes over; a
# later promotion is retried by the role watcher.
CONNECT_DELAYS: tuple[float, ...] = (1, 2, 4, 8, 15, 15, 15)
CONNECT_TIMEOUT = 10.0
# PostgreSQL's SQLSTATE while it starts or recovers and does not yet accept connections.
NOT_YET_ACCEPTING = "57P03"

# Most rows one transaction of `Storage.prune` deletes from a table (docs/specs/prune-in-batches.md).
PRUNE_BATCH = 10_000
ROLLUP_KEY = "rollup_watermark"
LOCATIONS_SOURCE_KEY = "locations.source"
DEVICE_SETTINGS_SOURCE_KEY = "device_settings.source"
# Present once the file's device labels have been copied (docs/specs/device-labels.md).
DEVICE_LABELS_KEY = "device_settings.labels"
FEATURES_KEY = "features"
FEATURES_SOURCE_KEY = "features.source"
USERS_SOURCE_KEY = "users.source"
ALERTS_KEY = "alerts.settings"
NOT_FOLLOWED_KEY = "alerts.not_followed"
ALERTS_SOURCE_KEY = "alerts.source"
SITE_SOURCE_KEY = "site.source"
SITE_LOCATION_KEY = "site.location"  # docs/specs/scheduled-events.md, Behavior 1
SCHEDULE_BASIS_KEY = "schedule.basis"  # docs/specs/scheduled-events.md, Behavior 3
UNITS_RETENTION_SOURCE_KEY = "units_retention.source"
SITE_SETTINGS_KEYS = (
    "app_name",
    "user_defaults",
    "branding",
    "site",
    SITE_SOURCE_KEY,
    SITE_LOCATION_KEY,
    "units",
    "retention",
    UNITS_RETENTION_SOURCE_KEY,
)


Audit = tuple[str, str, str | None, dict[str, Any] | None]
"""An audit row: actor, action, target and detail."""


PUSH_SUBS_PER_USER = 10  # docs/specs/push-endpoints.md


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
        await _wait_for_database(url)
        # Migrate on a dedicated engine with the per-backend transactional-DDL hook applied, so a
        # hard-stopped migration rolls back; dispose it before opening the runtime engine, which
        # keeps its normal transaction behavior (docs/specs/blue-green-standup.md).
        mig_engine = create_async_engine(url)
        migrate.make_ddl_transactional(mig_engine)
        try:
            await migrate.upgrade(mig_engine)
        finally:
            await mig_engine.dispose()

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

    # ---------------------------------------------------------------- property overrides
    async def load_overrides(self) -> dict[str, dict[str, dict[str, Any]]]:
        """Every admin override, by device ID then property."""
        out: dict[str, dict[str, dict[str, Any]]] = {}
        async with self.engine.connect() as conn:
            for r in await conn.execute(select(property_overrides)):
                out.setdefault(r.device_id, {})[r.property] = dict(r.fields)
        return out

    async def set_override(
        self, device_id: str, prop: str, fields: dict[str, Any], now: datetime
    ) -> None:
        where = (property_overrides.c.device_id == device_id) & (
            property_overrides.c.property == prop
        )
        async with self.engine.begin() as conn:
            await conn.execute(delete(property_overrides).where(where))
            await conn.execute(
                insert(property_overrides).values(
                    device_id=device_id, property=prop, fields=fields, updated_at=now
                )
            )

    async def delete_override(self, device_id: str, prop: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(property_overrides).where(
                    property_overrides.c.device_id == device_id,
                    property_overrides.c.property == prop,
                )
            )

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

    async def apply_seen(self, seen: Sequence[tuple[dict[str, Any], str | None]]) -> None:
        """Store described devices, each row with the provisional device it replaces, if any.

        A replaced device's raw messages, readings and alert events move to the new one, so no
        history is lost; its hourly rows and alert state are rebuilt rather than merged.
        """
        async with self.engine.begin() as conn:
            for row, replaces in seen:
                await self.upsert_device(conn, row)
                if replaces is None:
                    continue
                for tbl in (messages, readings, alert_events):
                    await conn.execute(
                        update(tbl).where(tbl.c.device_id == replaces).values(device_id=row["id"])
                    )
                await conn.execute(
                    delete(readings_hourly).where(readings_hourly.c.device_id == replaces)
                )
                await conn.execute(delete(alert_state).where(alert_state.c.device_id == replaces))
                await conn.execute(delete(devices).where(devices.c.id == replaces))

    async def apply_list(self, transport: str, ids: Collection[str]) -> None:
        """A transport's complete list: its own devices missing from it are unlisted."""
        async with self.engine.begin() as conn:
            await conn.execute(
                update(devices)
                .where(
                    and_(
                        devices.c.transport == transport,
                        devices.c.id.not_in(list(ids)),
                        devices.c.in_catalog.is_(True),
                    )
                )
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
        *,
        transport: str,
        listed: bool = False,
    ) -> None:
        """``listed`` lists the device; False leaves a stored device as it is."""
        async with self.engine.begin() as conn:
            listing = {"in_catalog": True} if listed else {}
            res = await conn.execute(
                update(devices)
                .where(devices.c.id == device_id)
                .values(last_seen=ts, last_state=merged_state, transport=transport, **listing)
            )
            if res.rowcount == 0:
                await conn.execute(
                    insert(devices).values(
                        id=device_id,
                        transport=transport,
                        friendly_name=friendly_name,
                        properties={},
                        last_seen=ts,
                        last_state=merged_state,
                        in_catalog=listed,
                        created_at=utcnow(),
                    )
                )
            await conn.execute(insert(messages).values(device_id=device_id, ts=ts, payload=payload))
            rows = [
                {"device_id": device_id, "property": p, "ts": ts, "value": v} for p, v in values
            ]
            if rows:
                await conn.execute(insert(readings), rows)

    async def set_availability(
        self,
        device_id: str,
        friendly_name: str,
        state: str,
        ts: datetime,
        *,
        transport: str,
        listed: bool = False,
    ) -> None:
        """A device's availability, its row made when it has none; ``listed`` lists it, and False
        leaves a stored device as it is."""
        async with self.engine.begin() as conn:
            listing = {"in_catalog": True} if listed else {}
            res = await conn.execute(
                update(devices)
                .where(devices.c.id == device_id)
                .values(availability=state, availability_at=ts, transport=transport, **listing)
            )
            if res.rowcount == 0:
                await conn.execute(
                    insert(devices).values(
                        id=device_id,
                        transport=transport,
                        friendly_name=friendly_name,
                        properties={},
                        availability=state,
                        availability_at=ts,
                        in_catalog=listed,
                        created_at=utcnow(),
                    )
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

    async def raw_pruned(
        self, device_id: str, prop: str, start: datetime, end: datetime, first: datetime | None
    ) -> bool:
        """Whether a stored hourly bucket lies wholly inside ``[start, end)`` and wholly before
        ``first``, the earliest raw reading there (anywhere inside with none): its readings
        were in the window and only pruning removes them (docs/specs/pruned-raw-window.md)."""
        last = (first or end) - timedelta(hours=1)
        if last < start:
            return False
        q = (
            select(readings_hourly.c.bucket)
            .where(
                readings_hourly.c.device_id == device_id,
                readings_hourly.c.property == prop,
                readings_hourly.c.bucket >= start,
                readings_hourly.c.bucket <= last,
            )
            .limit(1)
        )
        async with self.engine.connect() as conn:
            return (await conn.execute(q)).first() is not None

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

    # ---------------------------------------------------------------- rollup and retention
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

    async def _readings_cutoff(
        self, conn: AsyncConnection, now: datetime, readings_keep: timedelta
    ) -> datetime | None:
        """Readings before this are pruned: only those already rolled up, so none before the
        first rollup."""
        wm_raw = await self._get_kv(ROLLUP_KEY, conn)
        return min(now - readings_keep, datetime.fromisoformat(wm_raw)) if wm_raw else None

    async def prune(
        self, raw_messages: timedelta, readings_keep: timedelta, now: datetime | None = None
    ) -> None:
        """Delete raw messages and readings past retention a bounded amount at a time, so a large
        shortening never holds ingest's writes for long: `PRUNE_BATCH` rows per transaction, and
        whole chunks of readings on TimescaleDB."""
        now = now or utcnow()
        await self._delete_in_batches(messages, messages.c.id, messages.c.ts < now - raw_messages)
        async with self.engine.connect() as conn:
            cutoff = await self._readings_cutoff(conn, now, readings_keep)
        if cutoff is None:
            return
        if self.dialect == "sqlite":
            await self._delete_in_batches(readings, literal_column("rowid"), readings.c.ts < cutoff)
            return
        async with self.engine.begin() as conn:
            if self.timescale:
                await conn.execute(
                    text(
                        "SELECT drop_chunks('readings', older_than => CAST(:cutoff AS timestamptz))"
                    ),
                    {"cutoff": cutoff},
                )
            await conn.execute(delete(readings).where(readings.c.ts < cutoff))

    async def _delete_in_batches(
        self, table: Table, key: ColumnElement[Any], where: ColumnElement[bool]
    ) -> None:
        """Delete the rows of `table` that `where` selects, `PRUNE_BATCH` of them per
        transaction, chosen by `key`."""
        while True:
            batch = select(key).select_from(table).where(where).order_by(key).limit(PRUNE_BATCH)
            async with self.engine.begin() as conn:
                deleted = (await conn.execute(delete(table).where(key.in_(batch)))).rowcount
            if deleted < PRUNE_BATCH:
                return

    async def prune_counts(
        self, raw_messages: timedelta, readings_keep: timedelta, now: datetime | None = None
    ) -> dict[str, int]:
        """How many raw messages and readings `prune` would delete with these periods."""
        now = now or utcnow()
        async with self.engine.connect() as conn:
            count = select(func.count())
            n_messages = (
                await conn.execute(
                    count.select_from(messages).where(messages.c.ts < now - raw_messages)
                )
            ).scalar()
            cutoff = await self._readings_cutoff(conn, now, readings_keep)
            n_readings = 0
            if cutoff is not None:
                n_readings = (
                    await conn.execute(count.select_from(readings).where(readings.c.ts < cutoff))
                ).scalar() or 0
            return {"raw_messages": int(n_messages or 0), "readings": int(n_readings)}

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
                await self._set_kv(conn, DEVICE_LABELS_KEY, True)

    async def device_labels_copied(self) -> bool:
        return await self._get_kv(DEVICE_LABELS_KEY) is not None

    async def copy_device_labels(
        self, rows: Sequence[dict[str, Any]], actor: str, detail: dict[str, Any]
    ) -> None:
        """Upsert ``rows``, record the copy and audit it, in one transaction."""
        async with self.engine.begin() as conn:
            for row in rows:
                await conn.execute(
                    delete(device_settings).where(device_settings.c.device_id == row["device_id"])
                )
            if rows:
                await conn.execute(insert(device_settings), list(rows))
            await self._set_kv(conn, DEVICE_LABELS_KEY, True)
            await conn.execute(
                insert(audit_log).values(
                    ts=utcnow(),
                    actor=actor,
                    action="device_settings.labels",
                    target=None,
                    detail=detail,
                )
            )

    # ---------------------------------------------------------------- device kinds
    async def load_device_kinds(self) -> list[dict[str, Any]]:
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(select(device_kinds))).mappings()]

    async def add_device_kind(self, row: dict[str, Any], audit: Audit) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(insert(device_kinds).values(**row))
            await self._audit_in(conn, *audit)

    async def rename_device_kind(self, kind_id: str, name: str, audit: Audit) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(device_kinds).where(device_kinds.c.id == kind_id).values(name=name)
            )
            await self._audit_in(conn, *audit)

    async def remove_device_kind(
        self, kind_id: str, settings_rows: Sequence[dict[str, Any]], audit: Audit
    ) -> None:
        """Delete the kind and upsert ``settings_rows``, the device settings it leaves behind, in
        one transaction."""
        async with self.engine.begin() as conn:
            await conn.execute(delete(device_kinds).where(device_kinds.c.id == kind_id))
            for row in settings_rows:
                await conn.execute(
                    delete(device_settings).where(device_settings.c.device_id == row["device_id"])
                )
            if settings_rows:
                await conn.execute(insert(device_settings), list(settings_rows))
            await self._audit_in(conn, *audit)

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

    async def save_alert_state(self, row: dict[str, Any], audit: Audit | None = None) -> None:
        """Write an alert's state, and the audit row ``audit`` with it in one transaction."""
        async with self.engine.begin() as conn:
            await conn.execute(delete(alert_state).where(alert_state.c.key == row["key"]))
            await conn.execute(insert(alert_state).values(**row))
            if audit is not None:
                actor, action, target, detail = audit
                await conn.execute(
                    insert(audit_log).values(
                        ts=utcnow(), actor=actor, action=action, target=target, detail=detail
                    )
                )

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
            # A user keeps the new subscription and their newest others, up to PUSH_SUBS_PER_USER.
            c = push_subscriptions.c
            keep = (
                select(c.id)
                .where(c.user_id == user_id, c.id != row["id"])
                .order_by(c.created_at.desc(), c.id.desc())
                .limit(PUSH_SUBS_PER_USER - 1)
            )
            await conn.execute(
                delete(push_subscriptions).where(
                    c.user_id == user_id, c.id != row["id"], c.id.not_in(keep.scalar_subquery())
                )
            )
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

    # ---------------------------------------------------------------- users in Sensable
    async def users_in_database(self) -> bool:
        """Whether the users area is switched (docs/specs/users-in-zbui.md)."""
        return await self._get_kv(USERS_SOURCE_KEY) == "database"

    async def load_user_roles(self) -> list[dict[str, Any]]:
        """The users added in Sensable, by email."""
        async with self.engine.connect() as conn:
            res = await conn.execute(select(user_roles).order_by(user_roles.c.email))
            return [dict(r) for r in res.mappings()]

    async def _audit_in(
        self, conn: AsyncConnection, actor: str, action: str, target: str | None, detail: Any
    ) -> None:
        await conn.execute(
            insert(audit_log).values(
                ts=utcnow(), actor=actor, action=action, target=target, detail=detail
            )
        )

    async def import_user_roles(
        self, rows: list[dict[str, Any]], actor: str, detail: dict[str, Any]
    ) -> None:
        """Copy the file's users and set the source, with the audit row, in one transaction."""
        async with self.engine.begin() as conn:
            if rows:
                await conn.execute(insert(user_roles), rows)
            await self._set_kv(conn, USERS_SOURCE_KEY, "database")
            await self._audit_in(conn, actor, "users.import", None, detail)

    async def add_user_role(self, row: dict[str, Any]) -> None:
        """Raises ``IntegrityError`` when the email is already stored."""
        async with self.engine.begin() as conn:
            await conn.execute(insert(user_roles).values(**row))
            await self._audit_in(
                conn, row["added_by"], "user.add", row["email"], {"role": row["role"]}
            )

    async def change_user_role(
        self, email: str, old: str, role: str, actor: str, at: datetime
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(user_roles)
                .where(user_roles.c.email == email)
                .values(role=role, changed_by=actor, changed_at=at)
            )
            await self._audit_in(conn, actor, "user.update", email, {"from": old, "to": role})

    async def remove_user_role(self, email: str, old: str, actor: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(user_roles).where(user_roles.c.email == email))
            await self._audit_in(conn, actor, "user.remove", email, {"role": old})

    # ---------------------------------------------------------------- features
    async def load_features(self) -> dict[str, Any] | None:
        """The stored values once the area is switched (docs/specs/features-switch.md)."""
        if await self._get_kv(FEATURES_SOURCE_KEY) != "database":
            return None
        value: dict[str, Any] = await self._get_kv(FEATURES_KEY)
        return value

    async def save_features(
        self,
        values: dict[str, bool],
        audits: Sequence[tuple[str, str, str | None, dict[str, Any]]],
        *,
        switch: bool = False,
    ) -> None:
        """Store the values with their audit rows in one transaction."""
        async with self.engine.begin() as conn:
            await self._set_kv(conn, FEATURES_KEY, values)
            if switch:
                await self._set_kv(conn, FEATURES_SOURCE_KEY, "database")
            now = utcnow()
            for actor, action, target, detail in audits:
                await conn.execute(
                    insert(audit_log).values(
                        ts=now, actor=actor, action=action, target=target, detail=detail
                    )
                )

    async def load_site_settings(self) -> dict[str, Any]:
        """The stored site settings by key (docs/specs/site-settings.md); a key never set is
        absent."""
        async with self.engine.connect() as conn:
            res = await conn.execute(select(kv).where(kv.c.key.in_(SITE_SETTINGS_KEYS)))
            return {r.key: r.value for r in res}

    async def save_site_settings(
        self,
        values: dict[str, Any],
        audits: Sequence[tuple[str, str, str | None, dict[str, Any]]],
        *,
        switch: str | None = None,
        remove: Sequence[str] = (),
    ) -> None:
        """Store each of ``values`` under its key and remove the keys in ``remove``, with the
        audit rows, in one transaction; ``switch``, a source key, also marks that area as set
        in Sensable (docs/specs/site-area.md, docs/specs/units-retention.md)."""
        async with self.engine.begin() as conn:
            for key, value in values.items():
                await self._set_kv(conn, key, value)
            for key in remove:
                await conn.execute(delete(kv).where(kv.c.key == key))
            if switch is not None:
                await self._set_kv(conn, switch, "database")
            now = utcnow()
            for actor, action, target, detail in audits:
                await conn.execute(
                    insert(audit_log).values(
                        ts=now, actor=actor, action=action, target=target, detail=detail
                    )
                )

    async def load_site_icons(self) -> dict[str, bytes]:
        """The stored app icons by name (docs/specs/app-icons.md); empty when none are."""
        async with self.engine.connect() as conn:
            res = await conn.execute(select(site_icons))
            return {r.name: bytes(r.png) for r in res}

    async def save_site_icons(
        self, icons: dict[str, bytes], audit: tuple[str, str, str | None, dict[str, Any]]
    ) -> None:
        """Replace the stored icons with ``icons`` (none to remove them all), with the audit row,
        in one transaction."""
        actor, action, target, detail = audit
        async with self.engine.begin() as conn:
            await conn.execute(delete(site_icons))
            if icons:
                await conn.execute(
                    insert(site_icons), [{"name": n, "png": d} for n, d in icons.items()]
                )
            await conn.execute(
                insert(audit_log).values(
                    ts=utcnow(), actor=actor, action=action, target=target, detail=detail
                )
            )

    async def features_audit(self) -> list[dict[str, Any]]:
        """The features area's audit rows, newest first."""
        q = (
            select(audit_log)
            .where(audit_log.c.action.in_(("features.import", "features.update")))
            .order_by(audit_log.c.id.desc())
        )
        async with self.engine.connect() as conn:
            return [dict(r) for r in (await conn.execute(q)).mappings()]

    # ---------------------------------------------------------------- alerts area
    async def load_alerts(self) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
        """The stored settings and rules once the area is switched (docs/specs/alerts-switch.md)."""
        if await self._get_kv(ALERTS_SOURCE_KEY) != "database":
            return None
        settings: dict[str, Any] = await self._get_kv(ALERTS_KEY)
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(alert_rules.c.id, alert_rules.c.spec))).all()
        return settings, [{**spec, "id": rule_id} for rule_id, spec in rows]

    async def load_not_followed(self) -> dict[str, Any] | None:
        """`automation-not-followed`'s stored settings, or None when none were ever saved
        (docs/specs/automation-not-followed.md, Behavior 2)."""
        value: dict[str, Any] | None = await self._get_kv(NOT_FOLLOWED_KEY)
        return value

    async def save_alerts(
        self,
        settings: dict[str, Any],
        rules: Sequence[dict[str, Any]],
        *,
        audits: Sequence[tuple[str, str, str | None, dict[str, Any] | None]],
        switch: bool = False,
        unmute: Sequence[str] = (),
        devices: dict[str, dict[str, Any] | None] | None = None,
        not_followed: dict[str, Any] | None = None,
    ) -> None:
        """Replace the settings and every rule, remove ``unmute`` from every user's muted
        rules, write each of ``devices``' alert settings (``_write_device_alerts``) and
        ``not_followed`` when given, and write the audit rows, in one transaction."""
        async with self.engine.begin() as conn:
            for device_id, row in (devices or {}).items():
                await self._write_device_alerts(conn, device_id, row)
            await self._set_kv(conn, ALERTS_KEY, settings)
            if not_followed is not None:
                await self._set_kv(conn, NOT_FOLLOWED_KEY, not_followed)
            if switch:
                await self._set_kv(conn, ALERTS_SOURCE_KEY, "database")
            await conn.execute(delete(alert_rules))
            if rules:
                await conn.execute(
                    insert(alert_rules),
                    [
                        {"id": r["id"], "spec": {k: v for k, v in r.items() if k != "id"}}
                        for r in rules
                    ],
                )
            if unmute:
                gone = set(unmute)
                for uid, prefs in (await conn.execute(select(users.c.id, users.c.prefs))).all():
                    muted = (prefs or {}).get("push", {}).get("muted_rules") or []
                    if gone & set(muted):
                        push = {**prefs["push"], "muted_rules": [m for m in muted if m not in gone]}
                        await conn.execute(
                            update(users)
                            .where(users.c.id == uid)
                            .values(prefs={**prefs, "push": push})
                        )
            now = utcnow()
            for actor, action, target, detail in audits:
                await conn.execute(
                    insert(audit_log).values(
                        ts=now, actor=actor, action=action, target=target, detail=detail
                    )
                )

    async def load_device_alerts(self) -> dict[str, dict[str, Any]]:
        """Each device's ``{"off", "overrides"}`` (docs/specs/alerts-per-device.md)."""
        async with self.engine.connect() as conn:
            rows = (await conn.execute(select(device_alerts))).mappings().all()
        return {r["device_id"]: {"off": r["off"], "overrides": r["overrides"]} for r in rows}

    async def save_device_alerts(
        self, device_id: str, row: dict[str, Any] | None, audit: Audit
    ) -> None:
        """Write one device's alert settings and the audit row, in one transaction."""
        async with self.engine.begin() as conn:
            await self._write_device_alerts(conn, device_id, row)
            actor, action, target, detail = audit
            await conn.execute(
                insert(audit_log).values(
                    ts=utcnow(), actor=actor, action=action, target=target, detail=detail
                )
            )

    @staticmethod
    async def _write_device_alerts(
        conn: AsyncConnection, device_id: str, row: dict[str, Any] | None
    ) -> None:
        """Replace the device's row with ``{"off", "overrides"}``, or delete it for None."""
        await conn.execute(delete(device_alerts).where(device_alerts.c.device_id == device_id))
        if row is not None:
            await conn.execute(insert(device_alerts).values(device_id=device_id, **row))

    async def rule_ids_in_use(self) -> set[str]:
        """Rule ids in the event history or in any user's muted rules."""
        async with self.engine.connect() as conn:
            ids = set((await conn.scalars(select(alert_events.c.rule_id).distinct())).all())
            for prefs in (await conn.scalars(select(users.c.prefs))).all():
                ids.update((prefs or {}).get("push", {}).get("muted_rules") or [])
        return ids

    async def delete_alert_states(self, rule_id: str) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(delete(alert_state).where(alert_state.c.rule_id == rule_id))

    # ---------------------------------------------------------------- remote settings
    async def load_remote_settings(self) -> list[dict[str, Any]]:
        """Each device's latest request per setting (docs/specs/remote-settings.md)."""
        async with self.engine.connect() as conn:
            res = await conn.execute(select(remote_settings))
            return [dict(r) for r in res.mappings()]

    async def save_remote_request(self, row: dict[str, Any], audit: Audit | None = None) -> None:
        """Replace the device's row for the setting, with the audit row, in one transaction."""
        async with self.engine.begin() as conn:
            await conn.execute(
                delete(remote_settings).where(
                    remote_settings.c.device_id == row["device_id"],
                    remote_settings.c.key == row["key"],
                )
            )
            await conn.execute(insert(remote_settings).values(**row))
            if audit is not None:
                await self._audit_in(conn, *audit)

    # ---------------------------------------------------------------- automations
    async def load_automations(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Every output and every rule, rules in position order (docs/specs/automations.md)."""
        async with self.engine.connect() as conn:
            outs = await conn.execute(select(automation_outputs))
            rules = await conn.execute(
                select(automation_rules).order_by(automation_rules.c.position)
            )
            return [dict(r) for r in outs.mappings()], [dict(r) for r in rules.mappings()]

    async def load_automation_events(self) -> list[dict[str, Any]]:
        """Every output's events in position order (docs/specs/scheduled-events.md)."""
        async with self.engine.connect() as conn:
            res = await conn.execute(
                select(automation_events).order_by(automation_events.c.position)
            )
            return [dict(r) for r in res.mappings()]

    async def save_automation(
        self,
        output: dict[str, Any],
        rules: list[dict[str, Any]],
        events: list[dict[str, Any]],
        audit: Audit,
    ) -> tuple[list[int], list[int]]:
        """Create or replace an output's settings, rules and events, keeping its pause and its
        scheduled value, with the audit row, in one transaction. Answers the new rules' and
        events' ids in order."""
        key = (output["device_id"], output["property"])
        async with self.engine.begin() as conn:
            where = and_(
                automation_outputs.c.device_id == key[0], automation_outputs.c.property == key[1]
            )
            found = (await conn.execute(select(automation_outputs).where(where))).first()
            if found is None:
                await conn.execute(insert(automation_outputs).values(**output, paused_until=None))
            else:
                await conn.execute(update(automation_outputs).where(where).values(**output))
            ids: list[list[int]] = []
            for table, rows in ((automation_rules, rules), (automation_events, events)):
                await conn.execute(
                    delete(table).where(table.c.device_id == key[0], table.c.property == key[1])
                )
                made: list[int] = []
                for position, row in enumerate(rows):
                    res = await conn.execute(
                        insert(table).values(
                            device_id=key[0], property=key[1], position=position, **row
                        )
                    )
                    made.append(int(res.inserted_primary_key[0]))  # type: ignore[index]
                ids.append(made)
            await self._audit_in(conn, *audit)
            return ids[0], ids[1]

    async def delete_automation(self, device_id: str, prop: str, audit: Audit) -> None:
        async with self.engine.begin() as conn:
            for table in (automation_rules, automation_events):
                await conn.execute(
                    delete(table).where(table.c.device_id == device_id, table.c.property == prop)
                )
            await conn.execute(
                delete(automation_outputs).where(
                    automation_outputs.c.device_id == device_id,
                    automation_outputs.c.property == prop,
                )
            )
            await self._audit_in(conn, *audit)

    async def set_automation_pause(
        self, device_id: str, prop: str, until: datetime | None, audit: Audit | None
    ) -> None:
        """Store an output's pause (None: no pause), with the audit row if any, in one
        transaction."""
        await self._update_output(device_id, prop, {"paused_until": until}, audit)

    async def set_automation_scheduled(
        self, device_id: str, prop: str, value: str | None, at: datetime | None
    ) -> None:
        """Store an output's scheduled value and the instant of the occurrence that set it."""
        await self._update_output(device_id, prop, {"scheduled": value, "scheduled_at": at}, None)

    async def take_automation_event(
        self, device_id: str, prop: str, values: dict[str, Any], audit: Audit | None
    ) -> None:
        """Store what taking an output's occurrences changed (`events_through`, and its
        scheduled value and pause when one acted), with its audit row, in one transaction."""
        await self._update_output(device_id, prop, values, audit)

    async def _update_output(
        self, device_id: str, prop: str, values: dict[str, Any], audit: Audit | None
    ) -> None:
        async with self.engine.begin() as conn:
            await conn.execute(
                update(automation_outputs)
                .where(
                    automation_outputs.c.device_id == device_id,
                    automation_outputs.c.property == prop,
                )
                .values(**values)
            )
            if audit is not None:
                await self._audit_in(conn, *audit)

    async def schedule_basis(self) -> Any:
        return await self._get_kv(SCHEDULE_BASIS_KEY)

    async def set_schedule_basis(self, basis: dict[str, Any], through: datetime | None) -> None:
        """Store the schedule basis in force and, when ``through`` is given, set every output's
        `events_through` to it, in one transaction (docs/specs/scheduled-events.md, Behavior
        3)."""
        async with self.engine.begin() as conn:
            await self._set_kv(conn, SCHEDULE_BASIS_KEY, basis)
            if through is not None:
                await conn.execute(update(automation_outputs).values(events_through=through))

    async def fill_events_through(self, through: datetime) -> None:
        """Set `events_through` where it is not set yet."""
        async with self.engine.begin() as conn:
            await conn.execute(
                update(automation_outputs)
                .where(automation_outputs.c.events_through.is_(None))
                .values(events_through=through)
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


def _not_ready(exc: Exception) -> bool:
    """A database that is starting: no connection yet (refused, reset, unknown host, or no answer
    within ``CONNECT_TIMEOUT``, a ``TimeoutError``), or PostgreSQL answering that it does not yet
    accept connections. Anything else, such as a wrong password, will not change by waiting."""
    if isinstance(exc, OSError):
        return True
    return isinstance(exc, DBAPIError) and getattr(exc.orig, "sqlstate", None) == NOT_YET_ACCEPTING


async def _wait_for_database(url: str) -> None:
    """Return once a connection to ``url`` succeeds, retrying after each delay in
    ``CONNECT_DELAYS`` while the database is not ready; re-raise the last error after that, and
    any other error at once."""
    engine = create_async_engine(url)
    try:
        attempt = 0
        while True:
            attempt += 1
            try:
                async with asyncio.timeout(CONNECT_TIMEOUT), engine.connect():
                    return
            except Exception as exc:
                if not _not_ready(exc):
                    raise
                if attempt > len(CONNECT_DELAYS):
                    log.error(
                        "database unreachable after %d attempts; giving up",
                        attempt,
                        extra={"attempts": attempt, "error": repr(exc)},
                    )
                    raise
                delay = CONNECT_DELAYS[attempt - 1]
                log.warning(
                    "database not reachable yet (attempt %d); retrying in %ss",
                    attempt,
                    delay,
                    extra={"attempt": attempt, "retry_in_s": delay, "error": repr(exc)},
                )
            await asyncio.sleep(delay)
    finally:
        await engine.dispose()
