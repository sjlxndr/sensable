# SPDX-License-Identifier: Apache-2.0
"""Backfill dew point and absolute humidity from stored readings (docs/specs/derived-humidity.md).

The formula, the device rule and the tables are copied from ``sensable.derived`` and
``sensable.storage.tables`` as they were when this was written, so this migration keeps doing the
same thing when the application's copies change.

Revision ID: 0005
Revises: 0004
"""

import math
from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy import Connection, and_, delete, insert, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import aliased

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

DEW_POINT = "dew_point"
ABSOLUTE_HUMIDITY = "absolute_humidity"
KEYS = (DEW_POINT, ABSOLUTE_HUMIDITY)
BATCH = 10_000


class _UTCDateTime(sa.TypeDecorator[datetime]):
    """``timestamptz`` on Postgres, naive-UTC text on SQLite; UTC-aware in Python."""

    impl = sa.DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        value = value.astimezone(UTC)
        return value.replace(tzinfo=None) if dialect.name == "sqlite" else value

    def process_result_value(self, value: datetime | None, dialect: Any) -> datetime | None:
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


_JSON = sa.JSON().with_variant(JSONB(), "postgresql")

devices = sa.table(
    "devices",
    sa.column("id", sa.String),
    sa.column("properties", _JSON),
    sa.column("last_state", _JSON),
)
kv = sa.table("kv", sa.column("key", sa.String), sa.column("value", _JSON))
readings = sa.table(
    "readings",
    sa.column("device_id", sa.String),
    sa.column("property", sa.String),
    sa.column("ts", _UTCDateTime()),
    sa.column("value", sa.Float),
)
readings_hourly = sa.table(
    "readings_hourly",
    sa.column("device_id", sa.String),
    sa.column("property", sa.String),
    sa.column("bucket", _UTCDateTime()),
    sa.column("min", sa.Float),
    sa.column("max", sa.Float),
    sa.column("sum", sa.Float),
    sa.column("count", sa.Integer),
)


def _compute(t: float, rh: float) -> dict[str, float | None]:
    out: dict[str, float | None] = {DEW_POINT: None, ABSOLUTE_HUMIDITY: None}
    if not (math.isfinite(t) and math.isfinite(rh)) or rh <= 0 or rh > 105 or not -45 <= t <= 60:
        return out
    e = 6.112 * math.exp(17.62 * t / (243.12 + t)) * min(rh, 100.0) / 100
    g = math.log(e / 6.112)
    td = round(243.12 * g / (17.62 - g), 2)
    out[DEW_POINT] = td if td >= -45 else None
    out[ABSOLUTE_HUMIDITY] = round(216.7 * e / (273.15 + t), 2)
    return out


def _is_input(spec: Any, unit: str) -> bool:
    return isinstance(spec, dict) and spec.get("type") == "numeric" and spec.get("unit") == unit


def _targets(conn: Connection) -> dict[str, list[str]]:
    """Device id -> the derived keys it gets."""
    out = {}
    for r in conn.execute(select(devices.c.id, devices.c.properties)):
        props = r.properties or {}
        if _is_input(props.get("temperature"), "°C") and _is_input(props.get("humidity"), "%"):
            keys = [k for k in KEYS if k not in props]
            if keys:
                out[r.id] = keys
    return out


def _hour(ts: datetime) -> datetime:
    return ts.replace(minute=0, second=0, microsecond=0)


def _pairs(conn: Connection, device_id: str) -> Any:
    """Same-timestamp temperature and humidity readings, oldest first, in batches."""
    t, h = aliased(readings), aliased(readings)
    after: datetime | None = None
    while True:
        q = (
            select(t.c.ts, t.c.value.label("temp"), h.c.value.label("rh"))
            .join(h, and_(h.c.device_id == t.c.device_id, h.c.ts == t.c.ts))
            .where(
                t.c.device_id == device_id,
                t.c.property == "temperature",
                h.c.property == "humidity",
            )
            .order_by(t.c.ts)
            .limit(BATCH)
        )
        if after is not None:
            q = q.where(t.c.ts > after)
        rows = conn.execute(q).all()
        if not rows:
            return
        yield rows
        after = rows[-1].ts


def _backfill(conn: Connection, device_id: str, keys: list[str], wm: datetime | None) -> None:
    pairs_per_hour: dict[datetime, int] = defaultdict(int)
    per_hour: dict[tuple[str, datetime], list[float]] = defaultdict(list)
    for batch in _pairs(conn, device_id):
        rows = []
        for p in batch:
            pairs_per_hour[_hour(p.ts)] += 1
            values = _compute(p.temp, p.rh)
            for k in keys:
                v = values[k]
                if v is None:
                    continue
                rows.append({"device_id": device_id, "property": k, "ts": p.ts, "value": v})
                per_hour[(k, _hour(p.ts))].append(v)
        if rows:
            conn.execute(insert(readings), rows)
    if wm is None:
        return
    rolled = dict(
        conn.execute(
            select(readings_hourly.c.bucket, readings_hourly.c.count).where(
                readings_hourly.c.device_id == device_id,
                readings_hourly.c.property == "temperature",
                readings_hourly.c.bucket < wm,
            )
        ).all()
    )
    hourly = [
        {
            "device_id": device_id,
            "property": k,
            "bucket": bucket,
            "min": min(vals),
            "max": max(vals),
            "sum": sum(vals),
            "count": len(vals),
        }
        for (k, bucket), vals in per_hour.items()
        if bucket < wm and rolled.get(bucket) == pairs_per_hour[bucket]
    ]
    if hourly:
        conn.execute(insert(readings_hourly), hourly)


def upgrade() -> None:
    conn = op.get_bind()
    raw = conn.scalar(select(kv.c.value).where(kv.c.key == "rollup_watermark"))
    wm = datetime.fromisoformat(raw) if raw else None
    for device_id, keys in _targets(conn).items():
        _backfill(conn, device_id, keys, wm)


def downgrade() -> None:
    conn = op.get_bind()
    for device_id, keys in _targets(conn).items():
        for table in (readings, readings_hourly):
            conn.execute(
                delete(table).where(table.c.device_id == device_id, table.c.property.in_(keys))
            )
        state = conn.scalar(select(devices.c.last_state).where(devices.c.id == device_id))
        if state and any(k in state for k in keys):
            conn.execute(
                update(devices)
                .where(devices.c.id == device_id)
                .values(last_state={k: v for k, v in state.items() if k not in keys})
            )
