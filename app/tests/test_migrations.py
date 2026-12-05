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

from zbui.config import Settings
from zbui.storage.migrate import alembic_config
from zbui.storage.tables import JSONType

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
