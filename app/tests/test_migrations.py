# SPDX-License-Identifier: Apache-2.0
"""Migrations that the panel and designation data went through. Like the migrations, these name
the kinds that existed then (docs/specs/kind-add-ons.md, "Tests and checks")."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.config import Settings
from sensable.storage.migrate import alembic_config
from sensable.storage.tables import JSONType, UTCDateTime
from sensable.transports import installed as installed_transports

TH = "0xa4c1380000000001"  # greenhouse_th
PLUG = "0x282c020000000003"  # greenhouse_plug


def migrate(conn: sa.Connection, fn: Any, rev: str) -> None:
    cfg = alembic_config()
    cfg.attributes["connection"] = conn
    fn(cfg, rev)


async def _to_bench(conn: Any) -> None:
    """Take a row written at an old revision to head, then to the ID the bench transport lists
    the sensor under, so the app the test starts finds the device it describes."""
    await conn.run_sync(migrate, command.upgrade, "head")
    await conn.execute(
        sa.text("UPDATE alert_state SET device_id = :new, key = :key"),
        {"new": f"bench:{TH}", "key": f"greenhouse-too-cold|bench:{TH}"},
    )


def columns(conn: sa.Connection, table: str) -> set[str]:
    return {c["name"] for c in sa.inspect(conn).get_columns(table)}


@pytest.mark.empty_schema
def test_migration_0007_keeps_settings_and_drops_the_other_kind(settings: Settings) -> None:
    ds = sa.table(
        "device_settings",
        sa.column("device_id", sa.String()),
        sa.column("hidden", sa.Boolean()),
        sa.column("stale_after_seconds", sa.Integer()),
    )
    pt = sa.table(
        "panels",
        sa.column("id", sa.String()),
        sa.column("kind", sa.String()),
        sa.column("location_id", sa.String()),
        sa.column("position", sa.Integer()),
        sa.column("title", sa.String()),
        sa.column("settings", JSONType),
    )
    kept = sa.select(ds.c.device_id, ds.c.hidden, ds.c.stale_after_seconds).order_by(ds.c.device_id)
    rows = [(PLUG, True, 600), (TH, False, None)]

    def panel_row(pid: str, kind: str) -> dict[str, Any]:
        return {
            "id": pid,
            "kind": kind,
            "location_id": "greenhouse",
            "position": 0,
            "title": pid,
            "settings": {},
        }

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0006")
            await conn.execute(
                sa.insert(ds),
                [{"device_id": d, "hidden": h, "stale_after_seconds": s} for d, h, s in rows],
            )
            await conn.execute(sa.insert(pt), [panel_row("heater", "cycles")])
            await conn.run_sync(migrate, command.upgrade, "0007")
            assert "designation" in await conn.run_sync(columns, "device_settings")
            assert [tuple(r) for r in await conn.execute(kept)] == sorted(rows)
            assert [r[0] for r in await conn.execute(sa.select(pt.c.id))] == []
            await conn.execute(sa.insert(pt), [panel_row("temps", "chart")])
            await conn.run_sync(migrate, command.downgrade, "0006")
            assert "designation" not in await conn.run_sync(columns, "device_settings")
            assert [tuple(r) for r in await conn.execute(kept)] == sorted(rows)
            assert [r[0] for r in await conn.execute(sa.select(pt.c.id))] == []
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0008_allows_home_panels_and_its_downgrade_deletes_them(
    settings: Settings,
) -> None:
    pt = sa.table(
        "panels",
        sa.column("id", sa.String()),
        sa.column("kind", sa.String()),
        sa.column("location_id", sa.String()),
        sa.column("position", sa.Integer()),
        sa.column("title", sa.String()),
        sa.column("settings", JSONType),
    )

    def row(pid: str, loc: str | None) -> dict[str, Any]:
        return {
            "id": pid,
            "kind": "chart",
            "location_id": loc,
            "position": 0,
            "title": pid,
            "settings": {},
        }

    def nullable(conn: sa.Connection) -> bool:
        (col,) = [c for c in sa.inspect(conn).get_columns("panels") if c["name"] == "location_id"]
        return bool(col["nullable"])

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0007")
            assert not await conn.run_sync(nullable)
            await conn.execute(sa.insert(pt), [row("temps", "greenhouse")])
            await conn.run_sync(migrate, command.upgrade, "0008")
            assert await conn.run_sync(nullable)
            await conn.execute(sa.insert(pt), [row("compare", None)])
            ids = sa.select(pt.c.id).order_by(pt.c.id)
            assert [r[0] for r in await conn.execute(ids)] == ["compare", "temps"]
            await conn.run_sync(migrate, command.downgrade, "0007")
            assert not await conn.run_sync(nullable)
            assert [r[0] for r in await conn.execute(ids)] == ["temps"]
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0009_strips_built_in_values_from_saved_prefs(settings: Settings) -> None:
    ut = sa.table(
        "users",
        sa.column("id", sa.String()),
        sa.column("email", sa.String()),
        sa.column("prefs", JSONType),
        sa.column("created_at", sa.DateTime(timezone=True)),
    )
    full_copy = {
        "units": None,
        "push": {
            "enabled": True,
            "min_severity": "critical",
            "resolved": True,
            "muted_rules": ["too-hot"],
            "muted_locations": [],
            "sticky_critical": False,
        },
        "display": {"theme": "system", "clock": None, "range_hours": 24},
    }
    rows = {
        "full": full_copy,
        "units": {"units": "fahrenheit", "display": {"theme": "dark", "clock": "24h"}},
        "empty": {},
    }
    want = {
        "full": {
            "units": None,
            "push": {
                "min_severity": "critical",
                "muted_rules": ["too-hot"],
                "muted_locations": [],
                "sticky_critical": False,
            },
        },
        "units": {"units": "fahrenheit", "display": {"theme": "dark", "clock": "24h"}},
        "empty": {},
    }

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0008")
            now = sa.func.now()
            for k, v in rows.items():
                await conn.execute(
                    sa.insert(ut).values(id=k, email=f"{k}@example.com", prefs=v, created_at=now)
                )
            await conn.run_sync(migrate, command.upgrade, "0009")
            got = {r.id: r.prefs for r in await conn.execute(sa.select(ut.c.id, ut.c.prefs))}
            assert got == want
            await conn.run_sync(migrate, command.downgrade, "0008")
            got = {r.id: r.prefs for r in await conn.execute(sa.select(ut.c.id, ut.c.prefs))}
            assert got == want
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0010_adds_alert_rules_and_levels_and_an_old_row_reads_at_its_rules_level(
    settings: Settings,
) -> None:
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from sensable.api.app import create_app

    from .conftest import HeaderVerifier, site_config
    from .transports import TRANSPORTS, devices

    st = sa.table(
        "alert_state",
        sa.column("key", sa.String()),
        sa.column("rule_id", sa.String()),
        sa.column("device_id", sa.String()),
        sa.column("state", sa.String()),
        sa.column("since", UTCDateTime()),
        sa.column("value", sa.Float()),
        sa.column("last_notified_at", UTCDateTime()),
    )

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0009")
            assert {"severity", "peak"}.isdisjoint(await conn.run_sync(columns, "alert_state"))
            now = datetime(2026, 1, 1, tzinfo=UTC)
            await conn.execute(
                sa.insert(st),
                [
                    {
                        "key": f"greenhouse-too-cold|{TH}",
                        "rule_id": "greenhouse-too-cold",
                        "device_id": TH,
                        "state": "firing",
                        "since": now,
                        "value": 2.0,
                        "last_notified_at": now,
                    }
                ],
            )
            await conn.run_sync(migrate, command.upgrade, "0010")
            assert {"severity", "peak"} <= await conn.run_sync(columns, "alert_state")
            assert "alert_rules" in await conn.run_sync(lambda c: sa.inspect(c).get_table_names())
            kv = sa.table("kv", sa.column("key", sa.String()), sa.column("value", JSONType))
            switched = [
                {"key": "alerts.source", "value": "database"},
                {"key": "alerts.settings", "value": {}},
                {"key": "features.source", "value": "database"},
            ]
            await conn.execute(sa.insert(kv), switched)
            await conn.run_sync(migrate, command.downgrade, "0009")
            assert {"severity", "peak"}.isdisjoint(await conn.run_sync(columns, "alert_state"))
            keys = [r[0] for r in await conn.execute(sa.select(kv.c.key))]
            assert keys == ["features.source"]  # the area is no longer switched
            await conn.execute(sa.delete(kv))
            await conn.run_sync(migrate, command.upgrade, "0010")
            await _to_bench(conn)
        await eng.dispose()

    asyncio.run(go())
    cfg = site_config()
    rule = cfg.alerts.rules[0].model_copy(update={"severity": "critical"})
    cfg.alerts.rules[0] = rule
    app = create_app(
        settings, cfg, verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        assert [a["severity"] for a in c.get("/api/v1/alerts").json()] == ["critical"]
        assert (
            c.post("/api/v1/alerts/import", headers={"X-Requested-With": "sensable"}).status_code
            == 200
        )

        async def stored() -> list[Any]:
            e = create_async_engine(settings.database_url)
            async with e.connect() as conn:
                q = sa.text("SELECT severity, peak FROM alert_state")
                rows = list(await conn.execute(q))
            await e.dispose()
            return rows

        assert [tuple(r) for r in c.portal.call(stored)] == [("critical", "critical")]


@pytest.mark.empty_schema
def test_migration_0011_adds_the_acknowledgement_and_an_old_row_reads_unacknowledged(
    settings: Settings,
) -> None:
    from datetime import UTC, datetime

    from fastapi.testclient import TestClient

    from sensable.api.app import create_app

    from .conftest import HeaderVerifier, site_config
    from .transports import TRANSPORTS, devices

    st = sa.table(
        "alert_state",
        sa.column("key", sa.String()),
        sa.column("rule_id", sa.String()),
        sa.column("device_id", sa.String()),
        sa.column("state", sa.String()),
        sa.column("since", UTCDateTime()),
        sa.column("value", sa.Float()),
        sa.column("last_notified_at", UTCDateTime()),
        sa.column("severity", sa.String()),
        sa.column("peak", sa.String()),
    )
    acked = {"acked_by", "acked_at", "acked_until"}

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0010")
            assert acked.isdisjoint(await conn.run_sync(columns, "alert_state"))
            now = datetime(2026, 1, 1, tzinfo=UTC)
            await conn.execute(
                sa.insert(st),
                [
                    {
                        "key": f"greenhouse-too-cold|{TH}",
                        "rule_id": "greenhouse-too-cold",
                        "device_id": TH,
                        "state": "firing",
                        "since": now,
                        "value": 2.0,
                        "last_notified_at": now,
                        "severity": "warning",
                        "peak": "warning",
                    }
                ],
            )
            await conn.run_sync(migrate, command.upgrade, "0011")
            assert acked <= await conn.run_sync(columns, "alert_state")
            await conn.run_sync(migrate, command.downgrade, "0010")
            assert acked.isdisjoint(await conn.run_sync(columns, "alert_state"))
            await conn.run_sync(migrate, command.upgrade, "0011")
            await _to_bench(conn)
        await eng.dispose()

    asyncio.run(go())
    app = create_app(
        settings, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        got = [(a["state"], a["acknowledged"]) for a in c.get("/api/v1/alerts").json()]
        assert got == [("firing", None)]


@pytest.mark.empty_schema
def test_migration_0012_adds_device_alerts_and_its_downgrade_drops_them(
    settings: Settings,
) -> None:
    def tables(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    da = sa.table(
        "device_alerts",
        sa.column("device_id", sa.String()),
        sa.column("off", sa.Boolean()),
        sa.column("overrides", sa.JSON()),
    )

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0011")
            assert "device_alerts" not in await conn.run_sync(tables)
            await conn.run_sync(migrate, command.upgrade, "0012")
            assert await conn.run_sync(columns, "device_alerts") == {
                "device_id",
                "off",
                "overrides",
            }
            row = {"device_id": TH, "off": True, "overrides": {"offline": {"on": False}}}
            await conn.execute(sa.insert(da), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(da))).mappings()] == [row]
            await conn.run_sync(migrate, command.downgrade, "0011")
            assert "device_alerts" not in await conn.run_sync(tables)
            await conn.run_sync(migrate, command.upgrade, "0012")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0013_adds_card_properties_and_its_downgrade_drops_it(
    settings: Settings,
) -> None:
    ds = sa.table(
        "device_settings",
        sa.column("device_id", sa.String()),
        sa.column("hidden", sa.Boolean()),
        sa.column("card_properties", sa.JSON()),
    )

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0012")
            assert "card_properties" not in await conn.run_sync(columns, "device_settings")
            await conn.run_sync(migrate, command.upgrade, "0013")
            assert "card_properties" in await conn.run_sync(columns, "device_settings")
            row = {"device_id": TH, "hidden": False, "card_properties": ["humidity", "battery"]}
            await conn.execute(sa.insert(ds), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(ds))).mappings()] == [row]
            await conn.run_sync(migrate, command.downgrade, "0012")
            assert "card_properties" not in await conn.run_sync(columns, "device_settings")
            await conn.run_sync(migrate, command.upgrade, "0013")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0014_adds_user_roles_and_its_downgrade_returns_users_to_the_file(
    settings: Settings,
) -> None:
    def tables(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    kv = sa.table("kv", sa.column("key", sa.String()), sa.column("value", JSONType))

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0013")
            assert "user_roles" not in await conn.run_sync(tables)
            await conn.run_sync(migrate, command.upgrade, "0014")
            assert await conn.run_sync(columns, "user_roles") == {
                "email",
                "role",
                "added_by",
                "added_at",
                "changed_by",
                "changed_at",
            }
            await conn.execute(sa.insert(kv), [{"key": "users.source", "value": "database"}])
            await conn.run_sync(migrate, command.downgrade, "0013")
            assert "user_roles" not in await conn.run_sync(tables)
            left = await conn.scalar(sa.select(kv.c.value).where(kv.c.key == "users.source"))
            assert left is None
            await conn.run_sync(migrate, command.upgrade, "0014")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0015_adds_label_and_its_downgrade_forgets_the_copy(
    settings: Settings,
) -> None:
    ds = sa.table(
        "device_settings",
        sa.column("device_id", sa.String()),
        sa.column("hidden", sa.Boolean()),
        sa.column("label", sa.String()),
    )
    kv = sa.table("kv", sa.column("key", sa.String()), sa.column("value", sa.JSON()))

    async def keys(conn: Any) -> set[str]:
        return set((await conn.execute(sa.select(kv.c.key))).scalars())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0014")
            assert "label" not in await conn.run_sync(columns, "device_settings")
            await conn.run_sync(migrate, command.upgrade, "0015")
            assert "label" in await conn.run_sync(columns, "device_settings")
            row = {"device_id": TH, "hidden": False, "label": "Greenhouse sensor"}
            await conn.execute(sa.insert(ds), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(ds))).mappings()] == [row]
            await conn.execute(
                sa.insert(kv),
                [
                    {"key": "device_settings.labels", "value": True},
                    {"key": "device_settings.source", "value": "database"},
                ],
            )
            await conn.run_sync(migrate, command.downgrade, "0014")
            assert "label" not in await conn.run_sync(columns, "device_settings")
            assert await keys(conn) == {"device_settings.source"}
            await conn.run_sync(migrate, command.upgrade, "0015")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0016_adds_remote_settings_and_its_downgrade_drops_it(
    settings: Settings,
) -> None:
    """docs/specs/remote-settings.md, Behavior 6."""
    from datetime import UTC, datetime

    rs = sa.table(
        "remote_settings",
        sa.column("device_id", sa.String()),
        sa.column("key", sa.String()),
        sa.column("id", sa.String()),
        sa.column("value", JSONType),
        sa.column("status", sa.String()),
        sa.column("made_at", UTCDateTime()),
        sa.column("sends", sa.Integer()),
        sa.column("last_sent", UTCDateTime()),
        sa.column("ended_at", UTCDateTime()),
    )
    row = {
        "device_id": TH,
        "key": "temperature_units",
        "id": "00000000-0000-0000-0000-000000000001",
        "value": "fahrenheit",
        "status": "pending",
        "made_at": datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        "sends": 1,
        "last_sent": datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        "ended_at": None,
    }

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0015")
            assert "remote_settings" not in await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0016")
            await conn.execute(sa.insert(rs), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(rs))).mappings()] == [row]
            # One row per device and key.
            with pytest.raises(sa.exc.IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(sa.insert(rs), [{**row, "id": "other"}])
            await conn.run_sync(migrate, command.downgrade, "0015")
            assert "remote_settings" not in await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0016")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0017_adds_automations_and_its_downgrade_drops_them(
    settings: Settings,
) -> None:
    """docs/specs/automations.md, Storage."""
    from datetime import UTC, datetime

    outs = sa.table(
        "automation_outputs",
        sa.column("device_id", sa.String()),
        sa.column("property", sa.String()),
        sa.column("winner", sa.String()),
        sa.column("fallback", sa.String()),
        sa.column("pause_for", sa.Integer()),
        sa.column("paused_until", UTCDateTime()),
    )
    rules = sa.table(
        "automation_rules",
        sa.column("id", sa.Integer()),
        sa.column("device_id", sa.String()),
        sa.column("property", sa.String()),
        sa.column("position", sa.Integer()),
        sa.column("sensor_id", sa.String()),
        sa.column("sensor_property", sa.String()),
        sa.column("op", sa.String()),
        sa.column("value", sa.Float()),
        sa.column("hold", sa.Integer()),
        sa.column("set", sa.String()),
    )
    out = {
        "device_id": PLUG,
        "property": "state",
        "winner": "off",
        "fallback": "on",
        "pause_for": 3600,
        "paused_until": datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
    }
    rule = {
        "device_id": PLUG,
        "property": "state",
        "position": 0,
        "sensor_id": TH,
        "sensor_property": "temperature",
        "op": "below",
        "value": 12.8,
        "hold": 0,
        "set": "on",
    }

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            if conn.dialect.name == "sqlite":
                await conn.exec_driver_sql("PRAGMA foreign_keys=ON")
            await conn.run_sync(migrate, command.upgrade, "0016")
            assert not {"automation_outputs", "automation_rules"} & await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0017")
            await conn.execute(sa.insert(outs), [out])
            await conn.execute(sa.insert(rules), [rule, {**rule, "position": 1}])
            assert [dict(r) for r in (await conn.execute(sa.select(outs))).mappings()] == [out]
            # A rule belongs to an output that exists.
            with pytest.raises(sa.exc.IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(sa.insert(rules), [{**rule, "property": "other"}])
            # Removing the output removes its rules.
            await conn.execute(sa.delete(outs))
            assert (await conn.execute(sa.select(sa.func.count()).select_from(rules))).scalar() == 0
            await conn.run_sync(migrate, command.downgrade, "0016")
            assert not {"automation_outputs", "automation_rules"} & await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0017")
        await eng.dispose()

    asyncio.run(go())


# ---------------------------------------------------------------- 0018: namespaced device IDs
ALERT_SETTINGS = {
    "offline": {"on": False, "severity": "warning"},
    "stale": {"on": False, "severity": "warning", "after": None},
    "battery_low": {
        "on": False,
        "severity": "info",
        "percent": 20,
        "hysteresis": 5,
        "repeat": None,
    },
    "repeat": None,
    "max_notifications_per_hour": 10,
}
PH = "unknown-00112233aabbccdd"  # a placeholder for a device seen before Zigbee2MQTT listed it


def _t(name: str, *cols: Any) -> sa.TableClause:
    return sa.table(name, *(c if isinstance(c, sa.ColumnClause) else sa.column(c) for c in cols))


def _old_rows() -> dict[str, tuple[sa.TableClause, list[dict[str, Any]]]]:
    """A row at revision 0017 in every table and JSON field that holds a device ID
    (docs/specs/transports.md, Phase 1), with TH's readings in two chunks a month apart."""
    from datetime import UTC, datetime, timedelta

    from sensable.alert_config import RuleSpec

    now = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    old = now - timedelta(days=30)
    th_props = {
        "temperature": {
            "property": "temperature",
            "type": "numeric",
            "name": "temperature",
            "unit": "°C",
            "access": 5,
        },
        "temperature_units": {
            "property": "temperature_units",
            "type": "enum",
            "name": "temperature_units",
            "access": 7,
            "category": "config",
            "values": ["celsius", "fahrenheit"],
        },
    }
    plug_props = {
        "state": {
            "property": "state",
            "type": "binary",
            "name": "state",
            "access": 7,
            "value_on": "ON",
            "value_off": "OFF",
            "group": "switch",
        },
        "child_lock": {
            "property": "child_lock",
            "type": "binary",
            "name": "child_lock",
            "access": 7,
            "value_on": "LOCK",
            "value_off": "UNLOCK",
            "category": "config",
        },
    }
    rule = RuleSpec.model_validate(
        {
            "name": "Too cold",
            "device": TH,
            "location": None,
            "property": "temperature",
            "direction": "below",
            "hysteresis": 0,
            "hold": "0s",
            "repeat": None,
            "levels": {
                "info": {"on": False},
                "warning": {"on": True, "value": 5},
                "critical": {"on": False},
            },
        }
    ).model_dump(mode="json")
    chart = {
        "lines": [
            {"device": TH, "property": "temperature"},
            {"device": "Kitchen", "property": "temperature"},
        ],
        "shade": [PLUG, "Kitchen"],
    }
    dev = {"in_catalog": True, "properties": {}, "created_at": old, "last_state": {}}
    return {
        "devices": (
            _t(
                "devices",
                "id",
                "friendly_name",
                "in_catalog",
                "type",
                sa.column("properties", JSONType),
                sa.column("last_state", JSONType),
                sa.column("created_at", UTCDateTime()),
                sa.column("last_seen", UTCDateTime()),
            ),
            [
                {
                    **dev,
                    "id": TH,
                    "friendly_name": "greenhouse_th",
                    "type": "EndDevice",
                    "properties": th_props,
                    "last_state": {"temperature": 3.0},
                    "last_seen": now,
                },
                {
                    **dev,
                    "id": PLUG,
                    "friendly_name": "greenhouse_plug",
                    "type": "Router",
                    "properties": plug_props,
                    "last_state": {"state": "ON"},
                    "last_seen": now,
                },
                {
                    **dev,
                    "id": PH,
                    "friendly_name": "lost",
                    "type": None,
                    "in_catalog": False,
                    "last_seen": now,
                },
            ],
        ),
        "messages": (
            _t(
                "messages",
                "device_id",
                sa.column("ts", UTCDateTime()),
                sa.column("payload", JSONType),
            ),
            [{"device_id": TH, "ts": now, "payload": {"temperature": 3.0}}],
        ),
        "readings": (
            _t("readings", "device_id", "property", sa.column("ts", UTCDateTime()), "value"),
            [
                {"device_id": TH, "property": "temperature", "ts": old, "value": 9.0},
                {"device_id": TH, "property": "temperature", "ts": now, "value": 3.0},
                {"device_id": PLUG, "property": "state", "ts": now, "value": 1.0},
            ],
        ),
        "readings_hourly": (
            _t(
                "readings_hourly",
                "device_id",
                "property",
                sa.column("bucket", UTCDateTime()),
                "min",
                "max",
                "sum",
                "count",
            ),
            [
                {
                    "device_id": TH,
                    "property": "temperature",
                    "bucket": old,
                    "min": 9.0,
                    "max": 9.0,
                    "sum": 9.0,
                    "count": 1,
                }
            ],
        ),
        "kv": (
            _t("kv", "key", sa.column("value", JSONType)),
            [
                {"key": k, "value": v}
                for k, v in (
                    ("alerts.source", "database"),
                    ("alerts.settings", ALERT_SETTINGS),
                    ("device_settings.source", "database"),
                    ("device_settings.labels", True),
                    ("locations.source", "database"),
                    ("features.source", "database"),
                    ("features", {"control": True, "pairing": True, "metrics": True}),
                )
            ],
        ),
        "alert_rules": (
            _t("alert_rules", "id", sa.column("spec", JSONType)),
            [{"id": "too-cold", "spec": rule}],
        ),
        "alert_state": (
            _t(
                "alert_state",
                "key",
                "rule_id",
                "device_id",
                "state",
                sa.column("since", UTCDateTime()),
                "value",
                "severity",
                "peak",
            ),
            [
                {
                    "key": f"too-cold|{TH}",
                    "rule_id": "too-cold",
                    "device_id": TH,
                    "state": "firing",
                    "since": now,
                    "value": 3.0,
                    "severity": "warning",
                    "peak": "warning",
                }
            ],
        ),
        "alert_events": (
            _t(
                "alert_events",
                sa.column("ts", UTCDateTime()),
                "rule_id",
                "device_id",
                "kind",
                "severity",
                "title",
                "body",
            ),
            [
                {
                    "ts": now,
                    "rule_id": "too-cold",
                    "device_id": TH,
                    "kind": "fired",
                    "severity": "warning",
                    "title": "Too cold",
                    "body": f"{TH} reads 3 °C",
                }
            ],
        ),
        "device_alerts": (
            _t("device_alerts", "device_id", "off", sa.column("overrides", JSONType)),
            [{"device_id": PLUG, "off": True, "overrides": {}}],
        ),
        "locations": (
            _t("locations", "id", "name", "parent", "position"),
            [{"id": "greenhouse", "name": "Greenhouse", "parent": None, "position": 0}],
        ),
        "device_locations": (
            _t("device_locations", "device_id", "location_id"),
            [
                {"device_id": TH, "location_id": "greenhouse"},
                {"device_id": PLUG, "location_id": "greenhouse"},
            ],
        ),
        "device_settings": (
            _t("device_settings", "device_id", "hidden", "stale_after_seconds", "label"),
            [
                {
                    "device_id": TH,
                    "hidden": False,
                    "stale_after_seconds": None,
                    "label": "Bench sensor",
                }
            ],
        ),
        "panels": (
            _t(
                "panels",
                "id",
                "kind",
                "location_id",
                "position",
                "title",
                sa.column("settings", JSONType),
            ),
            [
                {
                    "id": "temps",
                    "kind": "chart",
                    "location_id": "greenhouse",
                    "position": 0,
                    "title": "Temps",
                    "settings": chart,
                }
            ],
        ),
        "audit_log": (
            _t(
                "audit_log",
                sa.column("ts", UTCDateTime()),
                "actor",
                "action",
                "target",
                sa.column("detail", JSONType),
            ),
            [
                {"ts": now, "actor": "a@example.com", "action": a, "target": t, "detail": d}
                for a, t, d in (
                    ("device.rename", TH, {"from": TH, "to": "greenhouse_th"}),
                    ("remote_setting.set", TH, {"key": "temperature_units"}),
                    ("automation.update", PLUG, {"rules": [{"sensor": TH}]}),
                    ("alert.ack", f"too-cold|{TH}", None),
                    ("alert.unack", f"too-cold|{TH}", None),
                    ("bridge.permit_join", PLUG, {"time": 60}),
                    ("alert_override.set", f"{TH}|too-cold", None),
                    ("alert_override.delete", f"{PLUG}|too-cold", None),
                    ("device.remove", None, None),
                    ("location.update", "greenhouse", None),
                    ("panel.update", "temps", None),
                    ("device.location", PH, None),
                )
            ],
        ),
        "remote_settings": (
            _t(
                "remote_settings",
                "device_id",
                "key",
                "id",
                sa.column("value", JSONType),
                "status",
                sa.column("made_at", UTCDateTime()),
                "sends",
            ),
            [
                {
                    "device_id": TH,
                    "key": "temperature_units",
                    "id": "00000000-0000-0000-0000-000000000001",
                    "value": "fahrenheit",
                    "status": "pending",
                    "made_at": now,
                    "sends": 1,
                }
            ],
        ),
        "automation_outputs": (
            _t(
                "automation_outputs",
                "device_id",
                "property",
                "winner",
                "fallback",
                "pause_for",
                sa.column("paused_until", UTCDateTime()),
            ),
            [
                {
                    "device_id": PLUG,
                    "property": "state",
                    "winner": "off",
                    "fallback": "on",
                    "pause_for": 3600,
                    "paused_until": None,
                },
                {
                    "device_id": PLUG,
                    "property": "child_lock",
                    "winner": "on",
                    "fallback": "off",
                    "pause_for": 600,
                    "paused_until": now,
                },
            ],
        ),
        "automation_rules": (
            _t(
                "automation_rules",
                "device_id",
                "property",
                "position",
                "sensor_id",
                "sensor_property",
                "op",
                "value",
                "hold",
                "set",
            ),
            [
                {
                    "device_id": PLUG,
                    "property": "state",
                    "position": 0,
                    "sensor_id": TH,
                    "sensor_property": "temperature",
                    "op": "below",
                    "value": 12.8,
                    "hold": 0,
                    "set": "on",
                },
                {
                    # The API stored a sensor named by friendly name as written.
                    "device_id": PLUG,
                    "property": "child_lock",
                    "position": 0,
                    "sensor_id": "greenhouse_th",
                    "sensor_property": "temperature",
                    "op": "above",
                    "value": 30.0,
                    "hold": 0,
                    "set": "on",
                },
            ],
        ),
    }


async def _seed_0017(conn: Any) -> None:
    await conn.run_sync(migrate, command.upgrade, "0017")
    for table, rows in _old_rows().values():
        await conn.execute(sa.insert(table), rows)
    if conn.dialect.name == "postgresql" and await conn.scalar(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'timescaledb'")
    ):
        await conn.execute(sa.text("SELECT compress_chunk(c) FROM show_chunks('readings') c"))


def z(device_id: str) -> str:
    return f"zigbee:{device_id}"


@pytest.mark.empty_schema
def test_migration_0018_prefixes_every_stored_device_id(settings: Settings) -> None:
    """docs/specs/transports.md, criterion 6."""

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await _seed_0017(conn)
            timescale = conn.dialect.name == "postgresql"
            if timescale:
                compressed = await conn.scalar(
                    sa.text(
                        "SELECT count(*) FROM timescaledb_information.chunks"
                        " WHERE hypertable_name = 'readings' AND is_compressed"
                    )
                )
                assert compressed == 2
            await conn.run_sync(migrate, command.upgrade, "0018")

            async def col(table: str, column: str = "device_id") -> list[Any]:
                c = sa.column(column)
                q = sa.select(c).select_from(sa.table(table)).order_by(c)
                return list((await conn.execute(q)).scalars())

            assert await col("devices", "id") == sorted([z(PLUG), z(TH), z(PH)])
            assert await col("devices", "transport") == ["zigbee2mqtt"] * 3
            for table in (
                "messages",
                "readings_hourly",
                "alert_state",
                "alert_events",
                "device_settings",
                "remote_settings",
            ):
                assert await col(table) == [z(TH)], table
            assert await col("readings") == [z(PLUG), z(TH), z(TH)]
            assert await col("device_alerts") == [z(PLUG)]
            assert await col("device_locations") == sorted([z(PLUG), z(TH)])
            assert await col("automation_outputs") == [z(PLUG), z(PLUG)]
            paused = await conn.scalar(
                sa.select(sa.column("paused_until", UTCDateTime()))
                .select_from(sa.table("automation_outputs"))
                .where(sa.column("property") == "child_lock")
            )
            assert paused == datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
            assert await col("automation_rules") == [z(PLUG), z(PLUG)]
            # A friendly name stays a name, as in the JSON references.
            assert await col("automation_rules", "sensor_id") == ["greenhouse_th", z(TH)]
            assert await col("alert_state", "key") == [f"too-cold|{z(TH)}"]
            rows = await conn.execute(sa.text("SELECT action, target, detail FROM audit_log"))
            audit = {a: (t, d if isinstance(d, dict | None) else json.loads(d)) for a, t, d in rows}
            assert {a: t for a, (t, _) in audit.items()} == {
                "device.rename": z(TH),
                "remote_setting.set": z(TH),
                "automation.update": z(PLUG),
                "alert.ack": f"too-cold|{z(TH)}",
                "alert.unack": f"too-cold|{z(TH)}",
                "bridge.permit_join": z(PLUG),
                "alert_override.set": f"{z(TH)}|too-cold",
                "alert_override.delete": f"{z(PLUG)}|too-cold",
                "device.remove": None,
                "location.update": "greenhouse",
                "panel.update": "temps",
                "device.location": z(PH),
            }
            # History keeps what was said at the time.
            assert audit["device.rename"][1] == {"from": TH, "to": "greenhouse_th"}
            assert audit["automation.update"][1] == {"rules": [{"sensor": TH}]}
            assert await col("alert_events", "body") == [f"{TH} reads 3 °C"]

            def js(v: Any) -> Any:
                return v if isinstance(v, dict) else json.loads(v)

            settings_ = js(await conn.scalar(sa.text("SELECT settings FROM panels")))
            assert settings_ == {
                "lines": [
                    {"device": z(TH), "property": "temperature"},
                    {"device": "Kitchen", "property": "temperature"},
                ],
                "shade": [z(PLUG), "Kitchen"],
            }
            spec = js(await conn.scalar(sa.text("SELECT spec FROM alert_rules")))
            assert spec["device"] == z(TH)
            if timescale:
                still = await conn.scalar(
                    sa.text(
                        "SELECT count(*) FROM timescaledb_information.chunks"
                        " WHERE hypertable_name = 'readings' AND is_compressed"
                    )
                )
                assert still == 2
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0018_downgrade_restores_every_device_id(settings: Settings) -> None:
    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await _seed_0017(conn)
            await conn.run_sync(migrate, command.upgrade, "0018")
            await conn.run_sync(migrate, command.downgrade, "0017")

            def canon(row: Any) -> str:
                # Untyped columns read a boolean back as an integer on SQLite.
                flat = {k: int(v) if isinstance(v, bool) else v for k, v in dict(row).items()}
                return json.dumps(flat, sort_keys=True, default=str)

            for name, (table, rows) in _old_rows().items():
                got = [r._mapping for r in await conn.execute(sa.select(table))]
                assert sorted(map(canon, got)) == sorted(map(canon, rows)), name

            def columns(sync: Any) -> list[str]:
                return [c["name"] for c in sa.inspect(sync).get_columns("devices")]

            assert "transport" not in await conn.run_sync(columns)
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
@pytest.mark.skipif(
    "zigbee2mqtt" not in {t.kind for t in installed_transports()},
    reason="the migrated devices belong to the zigbee2mqtt transport, which is not installed",
)
def test_after_0018_the_api_finds_a_device_under_its_new_id(settings: Settings) -> None:
    """docs/specs/transports.md, criterion 7: readings, alerts, settings, panels, rules and
    remote settings."""
    from importlib.util import find_spec
    from urllib.parse import quote

    from fastapi.testclient import TestClient

    from sensable.api.app import create_app

    from .conftest import HeaderVerifier, site_config

    async def seed() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await _seed_0017(conn)
        await eng.dispose()

    asyncio.run(seed())
    # The stored devices belong to Zigbee2MQTT, so this test runs the app with it enabled.
    app = create_app(
        settings.model_copy(update={"transports": ["zigbee2mqtt"]}),
        site_config(),
        verifier=HeaderVerifier(),
        background=False,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        th = f"/api/v1/devices/{quote(z(TH), safe='')}"
        assert c.get(th).status_code == 200, c.get(th).text
        assert c.get(th).json()["label"] == "Bench sensor"
        assert c.get(th).json()["location"]["id"] == "greenhouse"
        q = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-02T00:00:00Z", "resolution": "raw"}
        readings = c.get(f"{th}/properties/temperature/readings", params=q).json()
        assert [p["value"] for p in readings["items"]] == [3.0]
        q = {**q, "from": "2026-10-01T00:00:00Z", "resolution": "hour"}
        hourly = c.get(f"{th}/properties/temperature/readings", params=q).json()
        assert hourly["items"][0]["value"] == 9.0  # the stored hour
        assert [a["device_id"] for a in c.get("/api/v1/alerts").json()] == [z(TH)]
        assert [r["device"] for r in c.get("/api/v1/alerts/settings").json()["rules"]] == [z(TH)]
        panel = c.get("/api/v1/panels/temps").json()
        # The chart kind reads its own settings; .github/kind-removal runs this without it.
        if find_spec("sensable.panels.kinds.chart"):
            assert [x["device"] for x in panel["settings"]["lines"]] == [z(TH), "Kitchen"]
        rs = {r["key"]: r["request"] for r in c.get(f"{th}/remote-settings").json()}
        assert rs["temperature_units"]["device"] == z(TH)
        plug = f"/api/v1/devices/{quote(z(PLUG), safe='')}"
        outs = c.get(f"{plug}/automation").json()
        assert sorted(r["sensor"] for o in outs for r in o["rules"]) == ["greenhouse_th", z(TH)]
        assert c.get(f"{plug}/alerts").json()["off"] is True


# ---------------------------------------------------------------- 0019: property overrides
@pytest.mark.empty_schema
def test_migration_0019_adds_property_overrides_and_its_downgrade_drops_them(
    settings: Settings,
) -> None:
    """docs/specs/transports.md, Property specs (phase 2b)."""
    po = sa.table(
        "property_overrides",
        sa.column("device_id", sa.String()),
        sa.column("property", sa.String()),
        sa.column("fields", JSONType),
        sa.column("updated_at", UTCDateTime()),
    )
    row = {
        "device_id": f"zigbee2mqtt:{TH}",
        "property": "temperature",
        "fields": {"unit": "°F", "value_min": -40, "label": None},
        "updated_at": datetime(2026, 12, 9, 12, 0, tzinfo=UTC),
    }

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0018")
            assert "property_overrides" not in await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0019")
            await conn.execute(sa.insert(po), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(po))).mappings()] == [row]
            # One override per device and property.
            with pytest.raises(sa.exc.IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(sa.insert(po), [{**row, "fields": {"label": "x"}}])
            await conn.run_sync(migrate, command.downgrade, "0018")
            assert "property_overrides" not in await conn.run_sync(names)
            await conn.run_sync(migrate, command.upgrade, "0019")
        await eng.dispose()

    asyncio.run(go())


@pytest.mark.empty_schema
def test_migration_0020_adds_device_kinds_and_its_downgrade_drops_them(
    settings: Settings,
) -> None:
    """docs/specs/designation-kinds.md, Behavior 6: the migration only adds a table."""
    dk = sa.table("device_kinds", sa.column("id", sa.String()), sa.column("name", sa.String()))
    row = {"id": "light", "name": "Light"}

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0019")
            before = await conn.run_sync(names)
            assert "device_kinds" not in before
            await conn.run_sync(migrate, command.upgrade, "0020")
            assert await conn.run_sync(names) == before | {"device_kinds"}
            assert await conn.run_sync(columns, "device_kinds") == {"id", "name"}
            await conn.execute(sa.insert(dk), [row])
            assert [dict(r) for r in (await conn.execute(sa.select(dk))).mappings()] == [row]
            with pytest.raises(sa.exc.IntegrityError):
                async with conn.begin_nested():
                    await conn.execute(sa.insert(dk), [{**row, "name": "Lamp"}])
            await conn.run_sync(migrate, command.downgrade, "0019")
            assert await conn.run_sync(names) == before
            await conn.run_sync(migrate, command.upgrade, "0020")
        await eng.dispose()

    asyncio.run(go())


# ---------------------------------------------------------------- 0021: automation events
@pytest.mark.empty_schema
def test_migration_0021_adds_events_and_scheduled_columns_and_its_downgrade_drops_them(
    settings: Settings,
) -> None:
    """docs/specs/scheduled-events.md, Storage: the migration only adds."""
    new_columns = {"events_through", "scheduled", "scheduled_at"}

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0020")
            before = await conn.run_sync(names)
            outputs = await conn.run_sync(columns, "automation_outputs")
            assert "automation_events" not in before and not outputs & new_columns
            await conn.run_sync(migrate, command.upgrade, "0021")
            assert await conn.run_sync(names) == before | {"automation_events"}
            assert await conn.run_sync(columns, "automation_outputs") == outputs | new_columns
            assert await conn.run_sync(columns, "automation_events") == {
                "id",
                "device_id",
                "property",
                "position",
                "at",
                "time",
                "offset",
                "days",
                "set",
            }
            await conn.run_sync(migrate, command.downgrade, "0020")
            assert await conn.run_sync(names) == before
            assert await conn.run_sync(columns, "automation_outputs") == outputs
            await conn.run_sync(migrate, command.upgrade, "0021")
        await eng.dispose()

    asyncio.run(go())


# ---------------------------------------------------------------- 0022: site icons
@pytest.mark.empty_schema
def test_migration_0022_adds_site_icons_and_its_downgrade_drops_it(settings: Settings) -> None:
    """docs/specs/app-icons.md, Behavior 7: the migration only adds a table."""

    def names(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0021")
            before = await conn.run_sync(names)
            assert "site_icons" not in before
            await conn.run_sync(migrate, command.upgrade, "0022")
            assert await conn.run_sync(names) == before | {"site_icons"}
            assert await conn.run_sync(columns, "site_icons") == {"name", "png"}
            await conn.run_sync(migrate, command.downgrade, "0021")
            assert await conn.run_sync(names) == before
            await conn.run_sync(migrate, command.upgrade, "0022")
        await eng.dispose()

    asyncio.run(go())
