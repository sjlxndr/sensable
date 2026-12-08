# SPDX-License-Identifier: Apache-2.0
"""The derived-humidity backfill migration (docs/specs/derived-humidity.md, Backfill).

Runs on SQLite, and on TimescaleDB when SENSABLE_TEST_DATABASE_URL is set.
"""

import asyncio
import importlib.util
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from alembic import command
from sqlalchemy import Connection, insert, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.config import Settings
from sensable.storage import migrate
from sensable.storage.migrate import alembic_config
from sensable.storage.tables import devices, kv, readings, readings_hourly

BEFORE = "0004"
BACKFILL = "0005"
H0 = datetime(2026, 1, 1, 10, tzinfo=UTC)
WATERMARK = H0 + timedelta(hours=4)

A = "0xa000000000000001"  # temperature and humidity: both derived
B = "0xb000000000000001"  # reports its own dew_point: only absolute_humidity derived
C = "0xc000000000000001"  # temperature in °F: nothing derived

TEMP = {"property": "temperature", "type": "numeric", "name": "temperature", "unit": "°C"}
HUM = {"property": "humidity", "type": "numeric", "name": "humidity", "unit": "%"}
OWN_DP = {"property": "dew_point", "type": "numeric", "name": "dew_point", "unit": "°C"}


def _at(hour: int, minute: int) -> datetime:
    return H0 + timedelta(hours=hour, minutes=minute)


def _run(settings: Settings, fn: Callable[[Connection], Any]) -> Any:
    async def go() -> Any:
        eng = create_async_engine(settings.database_url)
        try:
            async with eng.begin() as conn:
                return await conn.run_sync(fn)
        finally:
            await eng.dispose()

    return asyncio.run(go())


def _migrate(settings: Settings, fn: Callable[[Any, str], None], rev: str) -> None:
    def go(conn: Connection) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = conn
        fn(cfg, rev)

    _run(settings, go)


def _device(id: str, props: list[dict[str, Any]], last_state: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": id,
        "friendly_name": id,
        "properties": {p["property"]: p for p in props},
        "last_state": last_state,
        "in_catalog": True,
        "created_at": H0,
    }


def _reading(dev: str, prop: str, ts: datetime, v: float) -> dict[str, Any]:
    return {"device_id": dev, "property": prop, "ts": ts, "value": v}


def _hourly(dev: str, prop: str, hour: int, vals: list[float]) -> dict[str, Any]:
    return {
        "device_id": dev,
        "property": prop,
        "bucket": _at(hour, 0),
        "min": min(vals),
        "max": max(vals),
        "sum": sum(vals),
        "count": len(vals),
    }


def _seed(settings: Settings, watermark: bool) -> None:
    rows: list[dict[str, Any]] = []
    hourly: list[dict[str, Any]] = []

    def pair(dev: str, ts: datetime, t: float, rh: float) -> None:
        rows.extend([_reading(dev, "temperature", ts, t), _reading(dev, "humidity", ts, rh)])

    # A, hour 0: three pairs, one refused (RH 150); the rollup counts all three messages.
    pair(A, _at(0, 0), 20, 50)
    pair(A, _at(0, 20), 20, 100)
    pair(A, _at(0, 40), 20, 150)
    hourly += [
        _hourly(A, "temperature", 0, [20, 20, 20]),
        _hourly(A, "humidity", 0, [50, 100, 150]),
    ]
    # A, hour 1: partly pruned, the rollup counted four messages and two pairs remain.
    pair(A, _at(1, 30), 10, 50)
    pair(A, _at(1, 45), 10, 50)
    hourly += [_hourly(A, "temperature", 1, [10] * 4), _hourly(A, "humidity", 1, [50] * 4)]
    # A, hour 2: one message carried temperature alone.
    pair(A, _at(2, 0), 20, 50)
    rows.append(_reading(A, "temperature", _at(2, 30), 21))
    hourly += [_hourly(A, "temperature", 2, [20, 21]), _hourly(A, "humidity", 2, [50])]
    # A, hour 3: every pair refused.
    pair(A, _at(3, 0), 20, 150)
    hourly += [_hourly(A, "temperature", 3, [20]), _hourly(A, "humidity", 3, [150])]
    # A, hour 4: after the watermark, not yet rolled up. RH 103 is clamped to saturation; the
    # last two are refused.
    pair(A, _at(4, 10), 20, 50)
    pair(A, _at(4, 20), 20, 103)
    pair(A, _at(4, 30), 60.01, 50)
    pair(A, _at(4, 40), 20, 0)
    # B: its own dew_point readings and rollup stay as they are.
    pair(B, _at(0, 0), 20, 50)
    rows.append(_reading(B, "dew_point", _at(0, 0), 11.5))
    hourly += [
        _hourly(B, "temperature", 0, [20]),
        _hourly(B, "humidity", 0, [50]),
        _hourly(B, "dew_point", 0, [11.5]),
    ]
    # C: °F, never derived.
    pair(C, _at(0, 0), 68, 50)
    hourly += [_hourly(C, "temperature", 0, [68]), _hourly(C, "humidity", 0, [50])]

    def go(conn: Connection) -> None:
        conn.execute(
            insert(devices),
            [
                _device(
                    A,
                    [TEMP, HUM],
                    {"temperature": 20, "dew_point": 9.26, "absolute_humidity": 8.62},
                ),
                _device(B, [TEMP, HUM, OWN_DP], {"dew_point": 11.5, "absolute_humidity": 8.62}),
                _device(C, [{**TEMP, "unit": "°F"}, HUM], {"temperature": 68}),
            ],
        )
        conn.execute(insert(readings), rows)
        conn.execute(insert(readings_hourly), hourly)
        if watermark:
            conn.execute(insert(kv).values(key="rollup_watermark", value=WATERMARK.isoformat()))

    _run(settings, go)


def _compress(settings: Settings) -> None:
    """On TimescaleDB, compress every readings chunk so the migration writes into compressed ones."""

    def go(conn: Connection) -> None:
        if conn.scalar(text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")) is None:
            return
        conn.execute(
            text(
                "SELECT compress_chunk(c, if_not_compressed => true) FROM show_chunks('readings') c"
            )
        )
        compressed = conn.scalar(
            text(
                "SELECT count(*) FROM timescaledb_information.chunks"
                " WHERE hypertable_name = 'readings' AND is_compressed"
            )
        )
        assert compressed, "no readings chunk was compressed"

    if settings.database_url.startswith("postgresql"):
        _run(settings, go)


def _readings(settings: Settings, dev: str, prop: str) -> list[tuple[datetime, float]]:
    def go(conn: Connection) -> list[tuple[datetime, float]]:
        q = (
            select(readings.c.ts, readings.c.value)
            .where(readings.c.device_id == dev, readings.c.property == prop)
            .order_by(readings.c.ts)
        )
        return [(r.ts, r.value) for r in conn.execute(q)]

    return _run(settings, go)


def _rollups(
    settings: Settings,
) -> dict[tuple[str, str, datetime], tuple[float, float, float, int]]:
    def go(conn: Connection) -> dict[tuple[str, str, datetime], tuple[float, float, float, int]]:
        return {
            # Rounded: the sum of rounded readings is not exact in binary floating point.
            (r.device_id, r.property, r.bucket): (r.min, r.max, round(r.sum, 6), r.count)
            for r in conn.execute(select(readings_hourly))
        }

    return _run(settings, go)


def _last_state(settings: Settings, dev: str) -> dict[str, Any]:
    def go(conn: Connection) -> dict[str, Any]:
        return conn.scalar(select(devices.c.last_state).where(devices.c.id == dev))

    return _run(settings, go)


@pytest.mark.empty_schema
def test_backfill_and_downgrade(settings: Settings) -> None:
    _migrate(settings, command.upgrade, BEFORE)
    _seed(settings, watermark=True)
    before = _rollups(settings)
    _compress(settings)

    _migrate(settings, command.upgrade, BACKFILL)

    assert _readings(settings, A, "dew_point") == [
        (_at(0, 0), 9.26),
        (_at(0, 20), 20.0),
        (_at(1, 30), 0.04),
        (_at(1, 45), 0.04),
        (_at(2, 0), 9.26),
        (_at(4, 10), 9.26),
        (_at(4, 20), 20.0),
    ]
    assert [v for _, v in _readings(settings, A, "absolute_humidity")] == [
        8.62,
        17.24,
        4.69,
        4.69,
        8.62,
        8.62,
        17.24,
    ]
    after = _rollups(settings)
    assert {k: after[k] for k in before} == before
    assert {k: v for k, v in after.items() if k not in before} == {
        (A, "dew_point", _at(0, 0)): (9.26, 20.0, 29.26, 2),
        (A, "absolute_humidity", _at(0, 0)): (8.62, 17.24, 25.86, 2),
        (B, "absolute_humidity", _at(0, 0)): (8.62, 8.62, 8.62, 1),
    }
    assert _readings(settings, B, "dew_point") == [(_at(0, 0), 11.5)]
    assert _readings(settings, B, "absolute_humidity") == [(_at(0, 0), 8.62)]
    assert _readings(settings, C, "dew_point") == []
    assert _readings(settings, C, "absolute_humidity") == []

    _compress(settings)
    _migrate(settings, command.downgrade, BEFORE)

    assert _readings(settings, A, "dew_point") == []
    assert _readings(settings, A, "absolute_humidity") == []
    assert _readings(settings, B, "absolute_humidity") == []
    assert _readings(settings, B, "dew_point") == [(_at(0, 0), 11.5)]
    assert _rollups(settings) == before
    assert _last_state(settings, A) == {"temperature": 20}
    assert _last_state(settings, B) == {"dew_point": 11.5}
    assert _last_state(settings, C) == {"temperature": 68}


@pytest.mark.empty_schema
def test_backfill_without_watermark_inserts_no_rollups(settings: Settings) -> None:
    _migrate(settings, command.upgrade, BEFORE)
    _seed(settings, watermark=False)
    before = _rollups(settings)

    _migrate(settings, command.upgrade, BACKFILL)

    assert len(_readings(settings, A, "dew_point")) == 7
    assert _rollups(settings) == before


def _batch_size() -> int:
    spec = importlib.util.spec_from_file_location(
        "m0005", migrate.MIGRATIONS / "versions" / "0005_derived_humidity.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return int(mod.BATCH)


@pytest.mark.empty_schema
def test_backfill_crosses_batches(settings: Settings) -> None:
    n = _batch_size() + 1
    _migrate(settings, command.upgrade, BEFORE)

    def go(conn: Connection) -> None:
        conn.execute(insert(devices), [_device(A, [TEMP, HUM], {})])
        conn.execute(
            insert(readings),
            [
                _reading(A, prop, H0 + timedelta(seconds=i), v)
                for i in range(n)
                for prop, v in (("temperature", 20), ("humidity", 50))
            ],
        )

    _run(settings, go)
    _migrate(settings, command.upgrade, BACKFILL)

    got = _readings(settings, A, "dew_point")
    assert len(got) == n
    assert got[-1] == (H0 + timedelta(seconds=n - 1), 9.26)
