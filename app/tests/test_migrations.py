# SPDX-License-Identifier: Apache-2.0
"""Migrations that the panel and designation data went through. Like the migrations, these name
the kinds that existed then (docs/specs/kind-add-ons.md, "Tests and checks")."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy.ext.asyncio import create_async_engine

from sensable.config import Settings
from sensable.storage.migrate import alembic_config
from sensable.storage.tables import JSONType, UTCDateTime

TH = "0xa4c1380000000001"  # greenhouse_th
PLUG = "0x282c020000000003"  # greenhouse_plug


def migrate(conn: sa.Connection, fn: Any, rev: str) -> None:
    cfg = alembic_config()
    cfg.attributes["connection"] = conn
    fn(cfg, rev)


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

    from .conftest import HeaderVerifier, bridge_devices, feed, site_config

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
        await eng.dispose()

    asyncio.run(go())
    cfg = site_config()
    rule = cfg.alerts.rules[0].model_copy(update={"severity": "critical"})
    cfg.alerts.rules[0] = rule
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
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

    from .conftest import HeaderVerifier, bridge_devices, feed, site_config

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
        await eng.dispose()

    asyncio.run(go())
    app = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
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
