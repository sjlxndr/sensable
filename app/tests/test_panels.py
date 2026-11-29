# SPDX-License-Identifier: Apache-2.0
"""Panels on locations (docs/specs/location-panels.md)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from alembic import command
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import create_async_engine

from zbui.api.app import create_app
from zbui.config import Settings, SiteConfig, load_site_config
from zbui.storage.migrate import alembic_config
from zbui.storage.tables import JSONType, audit_log

from .conftest import REPO, HeaderVerifier, bridge_devices, feed, site_config

H = {"X-Requested-With": "zbui"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
OPERATOR = {**H, "X-Test-User": "op@example.com"}
TH = "0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "0xa4c1380000000002"  # outdoor_th
PLUG = "0x282c020000000003"  # greenhouse_plug
NOBODY = "0xffffffffffffffff"
NOW = datetime(2026, 3, 2, 22, tzinfo=UTC)  # 16:00 in America/Chicago
TODAY = datetime(2026, 3, 2, 6, tzinfo=UTC)  # local midnight

HEATER: dict[str, Any] = {
    "kind": "cycles",
    "id": "heater",
    "location": "greenhouse",
    "title": "Heater",
    "settings": {
        "device": "greenhouse_plug",
        "property": "power",
        "above": 50,
        "compare": {"device": "outdoor_th", "property": "temperature"},
    },
}


def heater(**over: Any) -> dict[str, Any]:
    settings = {**HEATER["settings"], **over.pop("settings", {})}
    return {**HEATER, "settings": settings, **over}


def config(
    panels: list[dict[str, Any]] | None = None,
    devices: dict[str, Any] | None = None,
    **over: Any,
) -> SiteConfig:
    base: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse"},
    }
    base.update(devices or {})
    return site_config(devices=base, panels=[HEATER] if panels is None else panels, **over)


@contextmanager
def stack(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[TestClient]:
    app = create_app(settings, cfg or config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        yield c


@pytest.fixture
def now(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[datetime]]:
    box = [NOW]
    monkeypatch.setattr("zbui.api.routes.utcnow", lambda: box[0])
    yield box


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def switch(c: TestClient) -> Any:
    return c.post("/api/v1/device-settings/import", headers=H)


def preview(c: TestClient) -> Any:
    return c.get("/api/v1/device-settings/import")


def switch_locations(c: TestClient) -> None:
    assert c.post("/api/v1/locations/import", headers=H).status_code == 200


def hide(c: TestClient, dev: str, hidden: bool = True) -> None:
    r = c.patch(f"/api/v1/devices/{dev}/settings", json={"hidden": hidden}, headers=H)
    assert r.status_code == 200, r.text


def listing(c: TestClient, headers: dict[str, str] | None = None, **params: Any) -> Any:
    r = c.get("/api/v1/panels", params=params, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def ids(c: TestClient, **params: Any) -> list[str]:
    return [p["id"] for p in listing(c, **params)]


def panel(c: TestClient, pid: str, headers: dict[str, str] | None = None) -> Any:
    r = c.get(f"/api/v1/panels/{pid}", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def body(settings: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    b: dict[str, Any] = {
        "kind": "cycles",
        "location_id": "greenhouse",
        "title": "Pump",
        "settings": {"device": PLUG, "property": "power", "above": 10, **(settings or {})},
    }
    b.update(over)
    return b


def put_body(settings: dict[str, Any] | None = None, **over: Any) -> dict[str, Any]:
    b = body(settings, **over)
    if "kind" not in over:
        del b["kind"]
    return b


def add(c: TestClient, b: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.post("/api/v1/panels", json=b, headers=headers)


def put(c: TestClient, pid: str, b: dict[str, Any], headers: dict[str, str] = H) -> Any:
    return c.put(f"/api/v1/panels/{pid}", json=b, headers=headers)


def delete(c: TestClient, pid: str, headers: dict[str, str] = H) -> Any:
    return c.delete(f"/api/v1/panels/{pid}", headers=headers)


def order(c: TestClient, loc: str, pids: list[str], headers: dict[str, str] = H) -> Any:
    return c.put(f"/api/v1/locations/{loc}/panel-order", json={"ids": pids}, headers=headers)


def named(r: Any) -> str:
    """The field a 422 names: the API's detail, or the request validation error's location."""
    j = r.json()
    if j.get("errors"):
        return ".".join(str(x) for x in j["errors"][0]["loc"] if x != "body")
    return str(j["detail"])


def audits(c: TestClient, action: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with svc(c).storage.engine.connect() as conn:
            q = sa.select(audit_log).where(audit_log.c.action == action).order_by(audit_log.c.id)
            return [dict(r) for r in (await conn.execute(q)).mappings().all()]

    return c.portal.call(go)  # type: ignore[union-attr]


def capture_bus(c: TestClient) -> list[str]:
    seen: list[str] = []
    bus = svc(c).bus
    real = bus.publish

    def pub(event: str, data: dict[str, Any]) -> None:
        seen.append(event)
        real(event, data)

    bus.publish = pub
    return seen


def handle(c: TestClient, name: str, payload: dict[str, Any], at: datetime) -> None:
    raw = json.dumps(payload).encode()
    c.portal.call(svc(c).ingest.handle, f"zigbee2mqtt/{name}", raw, at)  # type: ignore[union-attr]


# ---------------------------------------------------------------- config (criterion 1)
def test_config_panel_defaults() -> None:
    cfg = site_config(
        panels=[
            {
                "kind": "cycles",
                "location": "greenhouse",
                "title": "  Well Pump #2 ",
                "settings": {"device": "greenhouse_plug", "property": "state"},
            },
            {
                "kind": "cycles",
                "location": "greenhouse",
                "title": "!!!",
                "settings": {"device": "greenhouse_plug", "property": "state"},
            },
        ]
    )
    a, b = cfg.panels
    assert (a.kind, a.id, a.location, a.title) == (
        "cycles",
        "well-pump-2",
        "greenhouse",
        "  Well Pump #2 ",
    )
    assert (a.settings.device, a.settings.property, a.settings.above, a.settings.compare) == (
        "greenhouse_plug",
        "state",
        0.0,
        None,
    )
    assert b.id == "panel"
    assert site_config().panels == []


def test_config_panel_location_is_not_checked_at_load() -> None:
    (p,) = site_config(panels=[heater(location="shed")]).panels
    assert p.location == "shed"


@pytest.mark.parametrize(
    "panels",
    [
        pytest.param([heater(), heater()], id="dup-id"),
        pytest.param([{k: v for k, v in HEATER.items() if k != "id"}] * 2, id="dup-defaulted-id"),
        pytest.param(
            [{k: v for k, v in HEATER.items() if k != "id"}, heater()], id="dup-with-explicit"
        ),
        pytest.param([{k: v for k, v in HEATER.items() if k != "kind"}], id="missing-kind"),
        pytest.param([heater(kind="gauge")], id="unknown-kind"),
        pytest.param([heater(id="Heater")], id="bad-id"),
        pytest.param([heater(id="a" * 64)], id="id-too-long"),
        pytest.param([{k: v for k, v in HEATER.items() if k != "location"}], id="missing-location"),
        pytest.param([heater(location="Green House")], id="bad-location"),
        pytest.param([{k: v for k, v in HEATER.items() if k != "title"}], id="missing-title"),
        pytest.param([heater(title="")], id="empty-title"),
        pytest.param([heater(title="x" * 61)], id="long-title"),
        pytest.param([heater(extra=1)], id="unknown-field"),
        pytest.param([heater(settings={"below": 5})], id="unknown-settings-field"),
        pytest.param(
            [heater(settings={"compare": {"device": "outdoor_th", "property": "t", "x": 1}})],
            id="unknown-compare-field",
        ),
        pytest.param([{**HEATER, "settings": {"property": "power"}}], id="missing-device"),
        pytest.param(
            [{**HEATER, "settings": {"device": "greenhouse_plug"}}], id="missing-property"
        ),
        pytest.param([{k: v for k, v in HEATER.items() if k != "settings"}], id="missing-settings"),
        pytest.param([{**HEATER, "property": "power"}], id="kind-field-at-top"),
    ],
)
def test_config_panel_refusals(panels: list[dict[str, Any]]) -> None:
    with pytest.raises(ValidationError):
        site_config(panels=panels)


def test_device_panels_key_is_removed() -> None:
    with pytest.raises(ValidationError, match="panels"):
        site_config(devices={"greenhouse_plug": {"panels": []}})


def test_example_config_places_the_heater_in_the_greenhouse() -> None:
    cfg = load_site_config(REPO / "config" / "zbui.example.yaml")
    (p,) = cfg.panels
    assert (p.kind, p.id, p.location, p.title) == ("cycles", "heater", "greenhouse", "Heater")
    assert (p.settings.device, p.settings.property) == ("greenhouse_plug", "power")
    assert p.settings.compare is not None
    assert (p.settings.compare.device, p.settings.compare.property) == ("outdoor_th", "temperature")


# ---------------------------------------------------------------- reader and order (criterion 2)
def mixed() -> list[dict[str, Any]]:
    return [
        heater(id="porch-a", location="porch", title="Porch A"),
        heater(id="gh-b", title="GH B"),
        heater(id="zz", location="shed", title="ZZ"),
        heater(id="gh-a", title="GH A"),
        heater(id="aa", location="barn", title="AA"),
    ]


def test_order_follows_the_layout_in_both_modes(settings: Settings) -> None:
    with stack(settings, config(mixed())) as c:
        expected = ["gh-b", "gh-a", "porch-a", "aa", "zz"]
        assert ids(c) == expected
        assert ids(c, location="greenhouse") == ["gh-b", "gh-a"]
        assert ids(c, location="porch") == ["porch-a"]
        assert switch(c).status_code == 200
        assert ids(c) == expected
        assert ids(c, location="greenhouse") == ["gh-b", "gh-a"]
        switch_locations(c)
        r = c.put("/api/v1/locations/order", json={"ids": ["porch", "greenhouse"]}, headers=H)
        assert r.status_code == 204
        assert ids(c) == ["porch-a", "gh-b", "gh-a", "aa", "zz"]


def test_panels_survive_a_restart_and_ignored_config_is_logged(
    settings: Settings, caplog: Any
) -> None:
    with stack(settings, config(mixed())) as c:
        switch(c)
        assert delete(c, "gh-b").status_code == 204
    caplog.clear()
    with caplog.at_level(logging.WARNING), stack(settings, config(mixed())) as c:
        assert ids(c) == ["gh-a", "porch-a", "aa", "zz"]
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert sum("5 panels" in m and "no longer" in m for m in msgs) == 1, msgs


def test_unplaced_panels_are_logged_at_start(settings: Settings, caplog: Any) -> None:
    with caplog.at_level(logging.WARNING), stack(settings, config(mixed())):
        pass
    msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    for pid, loc in (("aa", "barn"), ("zz", "shed")):
        assert any(pid in m and loc in m for m in msgs), (pid, msgs)
    assert not any("gh-a" in m for m in msgs)


# ---------------------------------------------------------------- storage (criterion 3)
def test_migration_keeps_device_settings_rows(settings: Settings) -> None:
    ds = sa.table(
        "device_settings",
        sa.column("device_id", sa.String()),
        sa.column("hidden", sa.Boolean()),
        sa.column("stale_after_seconds", sa.Integer()),
        sa.column("panels", JSONType),
    )
    kept = sa.select(ds.c.device_id, ds.c.hidden, ds.c.stale_after_seconds).order_by(ds.c.device_id)
    rows = [(PLUG, True, 600), (TH, False, None)]

    def migrate(conn: sa.Connection, fn: Any, rev: str) -> None:
        cfg = alembic_config()
        cfg.attributes["connection"] = conn
        fn(cfg, rev)

    def columns(conn: sa.Connection, table: str) -> set[str]:
        return {c["name"] for c in sa.inspect(conn).get_columns(table)}

    def tables(conn: sa.Connection) -> set[str]:
        return set(sa.inspect(conn).get_table_names())

    async def go() -> None:
        eng = create_async_engine(settings.database_url)
        async with eng.begin() as conn:
            await conn.run_sync(migrate, command.upgrade, "0004")
            await conn.execute(
                sa.insert(ds),
                [
                    {
                        "device_id": d,
                        "hidden": h,
                        "stale_after_seconds": s,
                        "panels": [{"kind": "cycles", "id": "x"}],
                    }
                    for d, h, s in rows
                ],
            )
            await conn.run_sync(migrate, command.upgrade, "0005")
            assert "panels" not in await conn.run_sync(columns, "device_settings")
            assert "panels" in await conn.run_sync(tables)
            assert [tuple(r) for r in await conn.execute(kept)] == sorted(rows)
            await conn.run_sync(migrate, command.downgrade, "0004")
            assert "panels" in await conn.run_sync(columns, "device_settings")
            assert "panels" not in await conn.run_sync(tables)
            assert [tuple(r) for r in await conn.execute(kept)] == sorted(rows)
            back = await conn.execute(sa.select(ds.c.panels))
            assert [r[0] for r in back] == [[], []]
        await eng.dispose()

    asyncio.run(go())


# ---------------------------------------------------------------- list and read (criterion 4)
def test_list_and_read(settings: Settings) -> None:
    with stack(settings) as c:
        expected = {
            "kind": "cycles",
            "id": "heater",
            "location_id": "greenhouse",
            "title": "Heater",
            "available": True,
            "placed": True,
            "settings": {
                "device": PLUG,
                "property": "power",
                "above": 50.0,
                "compare": {"device": OUTDOOR, "property": "temperature"},
            },
        }
        assert listing(c, headers=VIEWER) == [expected]
        assert listing(c, location="greenhouse") == [expected]
        assert listing(c, location="porch") == []
        assert panel(c, "heater", VIEWER) == expected
        r = c.get("/api/v1/panels", params={"location": "shed"})
        assert r.status_code == 404 and r.json()["detail"] == "location not found"
        r = c.get("/api/v1/panels/nope")
        assert r.status_code == 404 and r.json()["detail"] == "panel not found"


def test_unplaced_panel_is_listed_and_not_placed(settings: Settings) -> None:
    with stack(settings, config([heater(location="shed")])) as c:
        (p,) = listing(c)
        assert (p["location_id"], p["placed"], p["available"]) == ("shed", False, True)
        assert listing(c, location="greenhouse") == []
        r = c.get("/api/v1/panels", params={"location": "shed"})
        assert r.status_code == 404


@pytest.mark.parametrize("mode", ["config", "database"])
def test_hidden_device_panel_is_unavailable_and_leaks_nothing(
    settings: Settings, now: list[datetime], mode: str
) -> None:
    devices = {"greenhouse_plug": {"location": "greenhouse", "hidden": True}}
    with stack(settings, config(devices=devices if mode == "config" else None)) as c:
        handle(c, "greenhouse_plug", {"power": 1500}, NOW - timedelta(minutes=5))
        if mode == "database":
            switch(c)
            hide(c, PLUG)
        for who in (VIEWER, OPERATOR):
            p = panel(c, "heater", who)
            assert (p["available"], p["settings"]) == (False, None)
            assert listing(c, headers=who) == [p]
            assert PLUG not in json.dumps(listing(c, headers=who, location="greenhouse"))
        admin = panel(c, "heater")
        assert admin["available"] is False
        assert admin["settings"]["device"] == PLUG  # the IEEE address, for the admin to fix it
        for tail in ("summary", "cycles", "cycles/daily"):
            for who in (VIEWER, H):
                r = c.get(f"/api/v1/panels/heater/{tail}", headers=who)
                assert r.status_code == 404, (tail, r.text)
                assert PLUG not in r.text and "1500" not in r.text


def test_device_outside_the_device_list_is_unavailable(settings: Settings) -> None:
    with stack(settings) as c:
        feed(
            c,
            "zigbee2mqtt/bridge/devices",
            [d for d in bridge_devices() if d.get("ieee_address") != PLUG],
        )
        p = panel(c, "heater")
        assert p["available"] is False and p["settings"]["device"] == PLUG
        assert panel(c, "heater", VIEWER)["settings"] is None
        assert c.get("/api/v1/panels/heater/summary").status_code == 404


def test_unresolved_config_device_is_shown_as_written_to_admins(settings: Settings) -> None:
    with stack(settings, config([heater(settings={"device": "old_plug"})])) as c:
        admin = panel(c, "heater")
        assert admin["available"] is False and admin["settings"]["device"] == "old_plug"
        assert panel(c, "heater", VIEWER)["settings"] is None


@pytest.mark.parametrize("compare", ["hidden", "unknown", "outside"])
def test_unavailable_compare_is_null(settings: Settings, compare: str) -> None:
    devices = {"outdoor_th": {"location": "porch", "hidden": True}} if compare == "hidden" else {}
    settings_over = {"compare": {"device": "nope", "property": "temperature"}}
    cfg = config(
        [heater(settings=settings_over)] if compare == "unknown" else None, devices=devices
    )
    with stack(settings, cfg) as c:
        if compare == "outside":
            feed(
                c,
                "zigbee2mqtt/bridge/devices",
                [d for d in bridge_devices() if d.get("ieee_address") != OUTDOOR],
            )
        for who in (VIEWER, H):
            p = panel(c, "heater", who)
            assert p["available"] is True and p["settings"]["compare"] is None
        daily = c.get("/api/v1/panels/heater/cycles/daily", params={"days": 1}).json()
        assert daily["compare"] is None


# ---------------------------------------------------------------- cycles routes (criterion 5)
def test_cycles_routes_answer_for_the_panel_device(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        handle(c, "greenhouse_plug", {"power": 1500}, NOW - timedelta(minutes=50))
        handle(c, "greenhouse_plug", {"power": 0}, NOW - timedelta(minutes=20))
        r = c.get("/api/v1/panels/heater/cycles", headers=VIEWER)
        assert r.status_code == 200, r.text
        j = r.json()
        assert (j["device_id"], j["panel_id"], j["property"], j["above"]) == (
            PLUG,
            "heater",
            "power",
            50,
        )
        assert (j["starts"], j["completed"], j["on_seconds"]) == (1, 1, 1800)
        d = c.get("/api/v1/panels/heater/cycles/daily", params={"days": 2}).json()
        assert (d["device_id"], d["panel_id"], d["timezone"]) == (PLUG, "heater", "America/Chicago")
        assert d["compare"] == {"device_id": OUTDOOR, "property": "temperature", "unit": "°C"}
        assert d["items"][-1]["starts"] == 1


def test_cycles_routes_unknown_panel(settings: Settings) -> None:
    with stack(settings) as c:
        for tail in ("summary", "cycles", "cycles/daily"):
            r = c.get(f"/api/v1/panels/nope/{tail}")
            assert r.status_code == 404 and r.json()["detail"] == "panel not found"


# ---------------------------------------------------------------- summary (criterion 6)
def summary(c: TestClient) -> dict[str, Any]:
    r = c.get("/api/v1/panels/heater/summary", headers=VIEWER)
    assert r.status_code == 200, r.text
    j: dict[str, Any] = r.json()
    if j["since"] is not None:
        j["since"] = datetime.fromisoformat(j["since"].replace("Z", "+00:00"))
    return j


def power(c: TestClient, readings: list[tuple[datetime, float]]) -> None:
    for ts, w in readings:
        handle(c, "greenhouse_plug", {"power": w}, ts)


def test_summary_on_now(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        power(c, [(TODAY + timedelta(minutes=30), 1500), (TODAY + timedelta(hours=1), 0)])
        power(c, [(NOW - timedelta(hours=2), 1500), (NOW - timedelta(minutes=10), 1400)])
        assert summary(c) == {
            "kind": "cycles",
            "on": True,
            "since": NOW - timedelta(hours=2),
            "today_starts": 2,
            "today_on_seconds": 1800 + 7200,
        }


def test_summary_off_since_with_a_cycle_carried_in(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        power(c, [(TODAY - timedelta(hours=2), 1500), (TODAY + timedelta(hours=1), 0)])
        power(c, [(NOW - timedelta(minutes=5), 0)])
        assert summary(c) == {
            "kind": "cycles",
            "on": False,
            "since": TODAY + timedelta(hours=1),
            "today_starts": 0,
            "today_on_seconds": 3600,
        }


def test_summary_no_readings(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        assert summary(c) == {
            "kind": "cycles",
            "on": None,
            "since": None,
            "today_starts": 0,
            "today_on_seconds": 0,
        }


def test_summary_no_reading_within_the_site_stale_after(
    settings: Settings, now: list[datetime]
) -> None:
    with stack(settings) as c:  # alerts.defaults.stale_after: 2h
        power(c, [(NOW - timedelta(hours=3), 1500)])
        s = summary(c)
        assert (s["on"], s["since"], s["today_starts"]) == (None, None, 1)
        power(c, [(NOW - timedelta(minutes=110), 1500)])
        assert (summary(c)["on"], summary(c)["since"]) == (True, NOW - timedelta(hours=3))


def test_summary_uses_the_device_stale_after(settings: Settings, now: list[datetime]) -> None:
    devices = {"greenhouse_plug": {"location": "greenhouse", "stale_after": "4h"}}
    with stack(settings, config(devices=devices)) as c:
        power(c, [(NOW - timedelta(hours=3), 1500)])
        assert summary(c)["on"] is True
        power(c, [(NOW - timedelta(hours=3), 0)])  # same ts, the higher value is later
        assert summary(c)["on"] is True


def test_summary_defaults_to_7_days_and_since_is_null_after_7_days(
    settings: Settings, now: list[datetime]
) -> None:
    cfg = config(alerts={"defaults": {"stale_after": None}})
    with stack(settings, cfg) as c:
        power(c, [(NOW - timedelta(days=8), 1500)])
        assert summary(c)["on"] is None
        power(c, [(NOW - timedelta(days=6, hours=23), 1500)])
        s = summary(c)
        assert (s["on"], s["since"]) == (True, None)  # on, unchanged in the last 7 days
        power(c, [(NOW - timedelta(days=1), 0)])
        s = summary(c)
        assert (s["on"], s["since"]) == (False, NOW - timedelta(days=1))


def test_summary_today_matches_the_daily_route(settings: Settings, now: list[datetime]) -> None:
    with stack(settings) as c:
        power(c, [(TODAY - timedelta(hours=1), 1500), (TODAY + timedelta(hours=2), 0)])
        power(c, [(NOW - timedelta(hours=1), 1500)])
        day = c.get("/api/v1/panels/heater/cycles/daily", params={"days": 1}).json()["items"][0]
        s = summary(c)
        assert (s["today_starts"], s["today_on_seconds"]) == (day["starts"], day["on_seconds"])


# ---------------------------------------------------------------- writes (criterion 7)
def test_add_change_move_order_remove(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, body(title="  Pump  "))
        assert r.status_code == 201, r.text
        assert r.json() == {
            "kind": "cycles",
            "id": "pump",
            "location_id": "greenhouse",
            "title": "Pump",
            "available": True,
            "placed": True,
            "settings": {"device": PLUG, "property": "power", "above": 10.0, "compare": None},
        }
        assert add(c, body(location_id="porch")).json()["id"] == "pump-2"  # unique site-wide
        assert add(c, body(title="!!!", settings={"property": "state"})).json()["id"] == "panel"
        assert ids(c, location="greenhouse") == ["heater", "pump", "panel"]
        r = put(c, "pump", put_body(title="Well pump", settings={"above": 5}))
        assert r.status_code == 200, r.text
        assert (r.json()["id"], r.json()["title"], r.json()["settings"]["above"]) == (
            "pump",
            "Well pump",
            5.0,
        )
        assert ids(c, location="greenhouse") == ["heater", "pump", "panel"]  # kept its place
        r = put(c, "heater", put_body(title="Heater"))  # omitted compare removes it
        assert r.json()["settings"]["compare"] is None
        r = put(c, "pump", put_body(title="Well pump", location_id="porch"))
        assert r.json()["location_id"] == "porch"
        assert ids(c, location="porch") == ["pump-2", "pump"]  # moved to the end
        assert order(c, "porch", ["pump", "pump-2"]).status_code == 204
        assert ids(c, location="porch") == ["pump", "pump-2"]
        assert ids(c, location="greenhouse") == ["heater", "panel"]
        assert delete(c, "pump-2").status_code == 204
        assert ids(c) == ["heater", "panel", "pump"]
        assert c.get("/api/v1/panels/pump-2").status_code == 404
        assert c.get("/api/v1/panels/pump/cycles").status_code == 200


def test_panel_with_compare(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, body(settings={"compare": {"device": OUTDOOR, "property": "temperature"}}))
        assert r.status_code == 201, r.text
        assert r.json()["settings"]["compare"] == {"device": OUTDOOR, "property": "temperature"}


def test_kind_cannot_change(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        r = put(c, "heater", put_body(kind="cycles"))
        assert r.status_code == 422 and named(r) == "kind"


def test_writes_are_refused_in_config_mode(settings: Settings) -> None:
    with stack(settings) as c:
        rs = [
            add(c, body()),
            put(c, "heater", put_body()),
            delete(c, "heater"),
            order(c, "greenhouse", ["heater"]),
        ]
        assert [r.status_code for r in rs] == [409] * 4
        assert all("device-settings/import" in r.json()["detail"] for r in rs)
        assert ids(c) == ["heater"]


def test_unknown_panel_and_location_on_writes(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for r in (put(c, "nope", put_body()), delete(c, "nope")):
            assert r.status_code == 404 and r.json()["detail"] == "panel not found"
        r = order(c, "shed", [])
        assert r.status_code == 404 and r.json()["detail"] == "location not found"


def test_each_write_publishes_site(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        seen = capture_bus(c)
        add(c, body())
        put(c, "pump", put_body(title="Pump 2"))
        order(c, "greenhouse", ["pump", "heater"])
        delete(c, "pump")
        add(c, body(title=""))  # refused: no event
        assert seen.count("site") == 4
        assert ids(c) == ["heater"]


def test_writes_are_audited(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, body())
        put(c, "pump", put_body(settings={"above": 20}))
        order(c, "greenhouse", ["pump", "heater"])
        delete(c, "pump")
        for action, target, detail in [
            ("panel.create", "pump", {"id": "pump", "kind": "cycles", "title": "Pump"}),
            ("panel.update", "pump", {"location_id": "greenhouse", "title": "Pump"}),
            ("panel.order", "greenhouse", {"ids": ["pump", "heater"]}),
            ("panel.delete", "pump", None),
        ]:
            (row,) = audits(c, action)
            assert (row["actor"], row["target"]) == ("admin@example.com", target), action
            if detail is None:
                assert row["detail"] is None
            else:
                assert detail.items() <= row["detail"].items(), (action, row["detail"])
        assert audits(c, "panel.update")[0]["detail"]["settings"]["above"] == 20.0


def test_concurrent_adds_take_the_locks(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        admin = svc(c).device_settings_admin

        async def both() -> list[Any]:
            return await asyncio.gather(
                admin.add_panel("admin@example.com", body(title="Pump")),
                admin.add_panel("admin@example.com", body(title="Pump")),
            )

        c.portal.call(both)  # type: ignore[union-attr]
        assert sorted(ids(c)) == ["heater", "pump", "pump-2"]


def test_a_write_holds_the_locations_lock_then_the_settings_lock(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        s = svc(c)

        async def go() -> list[bool]:
            seen: list[bool] = []
            real = s.storage.save_panels

            async def spy(rows: Any) -> None:
                seen.extend([s.locations.lock.locked(), s.device_settings_admin.lock.locked()])
                await real(rows)

            s.storage.save_panels = spy
            await s.device_settings_admin.add_panel("admin@example.com", body())
            s.storage.save_panels = real
            return seen

        assert c.portal.call(go) == [True, True]  # type: ignore[union-attr]


def test_a_failed_commit_leaves_the_panels_as_they_were(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with stack(settings) as c:
        switch(c)
        storage = svc(c).storage

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database gone")

        real = storage.save_panels
        monkeypatch.setattr(storage, "save_panels", fail)
        with pytest.raises(RuntimeError):
            c.portal.call(svc(c).device_settings_admin.add_panel, "admin@example.com", body())  # type: ignore[union-attr]
        assert ids(c) == ["heater"]
        monkeypatch.setattr(storage, "save_panels", real)
        assert add(c, body()).status_code == 201  # the locks were released


def test_title_markup_is_kept_verbatim(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        title = "<img src=x onerror=alert(1)>"
        r = add(c, body(title=title))
        assert r.status_code == 201, r.text
        assert panel(c, r.json()["id"])["title"] == title


# ---------------------------------------------------------------- switch (criterion 8)
def test_switch_copies_panels(settings: Settings) -> None:
    cfg = config(
        [
            heater(title="  Heater "),
            heater(id="ghost", settings={"device": "old_plug"}),
            heater(id="far", settings={"compare": {"device": "nope", "property": "temperature"}}),
            heater(id="shed", location="shed"),
            heater(id="by-ieee", settings={"device": PLUG, "compare": None}),
        ],
        devices={"outdoor_th": {"location": "porch", "hidden": True}},
    )
    with stack(settings, cfg) as c:
        expected = {
            "devices": 1,
            "panels": 4,
            "unresolved": ["panels.ghost.settings.device"],
            "unresolved_optional": [
                "panels.far.settings.compare.device",
                "panels.heater.settings.compare.device",
                "panels.shed.settings.compare.device",
            ],
            "invalid": [],
        }
        assert preview(c).json() == expected
        r = switch(c)
        assert r.status_code == 200, r.text
        assert r.json() == expected
        assert ids(c) == ["heater", "far", "by-ieee", "shed"]
        p = panel(c, "heater")
        assert p["title"] == "Heater" and p["settings"]["device"] == PLUG
        hide(c, OUTDOOR, False)
        assert panel(c, "heater")["settings"]["compare"] is None  # dropped, not hidden
        assert panel(c, "shed")["placed"] is False
        (row,) = audits(c, "device_settings.import")
        assert row["detail"] == expected


def test_switch_copies_a_panel_on_a_hidden_device(settings: Settings) -> None:
    devices = {"greenhouse_plug": {"location": "greenhouse", "hidden": True}}
    with stack(settings, config(devices=devices)) as c:
        assert switch(c).json()["panels"] == 1
        p = panel(c, "heater")
        assert p["available"] is False and p["settings"]["device"] == PLUG
        hide(c, PLUG, False)
        p = panel(c, "heater")
        assert p["available"] is True
        assert p["settings"]["compare"] == {"device": OUTDOOR, "property": "temperature"}


@pytest.mark.parametrize(
    ("p", "path"),
    [
        (heater(settings={"property": "pwer"}), "panels.heater.settings.property"),
        (heater(title="Heat\x07er"), "panels.heater.title"),
        (heater(settings={"above": float("inf")}), "panels.heater.settings.above"),
        (
            heater(settings={"compare": {"device": "outdoor_th", "property": "nope"}}),
            "panels.heater.settings.compare.property",
        ),
        (heater(settings={"property": "power_on_behavior"}), "panels.heater.settings.property"),
    ],
)
def test_switch_refuses_invalid_config(settings: Settings, p: dict[str, Any], path: str) -> None:
    with stack(settings, config([p])) as c:
        body_ = preview(c).json()
        assert [x.split(":")[0] for x in body_["invalid"]] == [path]
        r = switch(c)
        assert r.status_code == 422
        assert r.json()["invalid"] == body_["invalid"]
        assert c.get("/api/v1/site").json()["device_settings_source"] == "config"
        assert audits(c, "device_settings.import") == []


def test_switch_refuses_more_than_20_panels_in_a_location(settings: Settings) -> None:
    many = [heater(id=f"p{i}", title=f"P{i}") for i in range(21)]
    with stack(settings, config([*many, heater(id="porch", location="porch")])) as c:
        invalid = [x.split(":")[0] for x in preview(c).json()["invalid"]]
        assert invalid == [f"panels.p{i}.location" for i in range(21)]
        assert switch(c).status_code == 422


def test_switch_is_one_transaction(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    devices = {"greenhouse_th": {"location": "greenhouse", "stale_after": "30m"}}
    with stack(settings, config(devices=devices)) as c:
        storage = svc(c).storage

        async def fail(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("database gone")

        monkeypatch.setattr(storage, "_replace_panels", fail)
        with pytest.raises(RuntimeError):
            c.portal.call(svc(c).device_settings_admin.import_, "admin@example.com")  # type: ignore[union-attr]
        monkeypatch.undo()
        assert c.portal.call(storage.load_device_settings) == []  # type: ignore[union-attr]
        assert c.portal.call(storage.load_panels) == []  # type: ignore[union-attr]
        assert not c.portal.call(storage.device_settings_in_database)  # type: ignore[union-attr]
        assert c.get("/api/v1/site").json()["device_settings_source"] == "config"


# ---------------------------------------------------------------- location delete (criterion 9)
def test_location_delete_is_refused_while_panels_name_it(settings: Settings) -> None:
    with stack(settings, config([heater(location="porch")])) as c:
        switch_locations(c)
        r = c.delete("/api/v1/locations/porch", headers=H)
        assert r.status_code == 409
        assert r.json()["detail"] == "config/zbui.yaml panels name this location: heater"
        assert c.post("/api/v1/locations", json={"name": "Shed"}, headers=H).status_code == 201
        switch(c)
        assert add(c, body(location_id="shed")).status_code == 201
        for loc in ("porch", "shed"):
            r = c.delete(f"/api/v1/locations/{loc}", headers=H)
            assert r.status_code == 409
            assert r.json()["detail"] == "location has panels; move or delete them first"
        assert delete(c, "pump").status_code == 204
        assert c.delete("/api/v1/locations/shed", headers=H).status_code == 204
        assert "shed" not in [x["id"] for x in c.get("/api/v1/site").json()["locations"]]


# ---------------------------------------------------------------- unplaced (criterion 11)
def test_unplaced_panel_can_be_moved_or_removed(settings: Settings) -> None:
    with stack(
        settings, config([heater(location="shed"), heater(id="barn", location="barn")])
    ) as c:
        switch(c)
        assert [p["placed"] for p in listing(c)] == [False, False]
        r = put(c, "heater", put_body(title="Heater", location_id="greenhouse"))
        assert r.status_code == 200 and r.json()["placed"] is True
        assert ids(c, location="greenhouse") == ["heater"]
        assert delete(c, "barn").status_code == 204
        assert ids(c) == ["heater"]


# ---------------------------------------------------------------- validation (criterion 12)
@pytest.mark.parametrize(
    ("b", "field"),
    [
        (body(title=""), "title"),
        (body(title="   "), "title"),
        (body(title="x" * 61), "title"),
        (body(title="Pu\x00mp"), "title"),
        (body(location_id="shed"), "location_id"),
        (body(kind="gauge"), "kind"),
        (body(settings={"device": "greenhouse_plug"}), "settings.device"),
        (body(settings={"device": NOBODY}), "settings.device"),
        (body(settings={"property": "nope"}), "settings.property"),
        (body(settings={"property": "power_on_behavior"}), "settings.property"),
        (body(settings={"above": "inf"}), "settings.above"),
        (body(settings={"above": "nan"}), "settings.above"),
        (
            body(settings={"compare": {"device": "outdoor_th", "property": "temperature"}}),
            "settings.compare.device",
        ),
        (
            body(settings={"compare": {"device": NOBODY, "property": "temperature"}}),
            "settings.compare.device",
        ),
        (
            body(settings={"compare": {"device": OUTDOOR, "property": "nope"}}),
            "settings.compare.property",
        ),
        (
            body(settings={"compare": {"device": PLUG, "property": "state"}}),
            "settings.compare.property",
        ),
        (body(extra=1), "extra"),
        (body(settings={"extra": 1}), "settings.extra"),
        (
            body(settings={"compare": {"device": OUTDOOR, "property": "temperature", "x": 1}}),
            "settings.compare.x",
        ),
        ({k: v for k, v in body().items() if k != "settings"}, "settings"),
    ],
)
def test_write_refusals(settings: Settings, b: dict[str, Any], field: str) -> None:
    with stack(settings) as c:
        switch(c)
        r = add(c, b)
        assert r.status_code == 422, r.text
        assert named(r).startswith(field), r.text
        if field != "kind":
            pb = {k: v for k, v in b.items() if k != "kind"}
            r = put(c, "heater", pb)
            assert r.status_code == 422, r.text
            assert named(r).startswith(field), r.text
        assert ids(c) == ["heater"]
        assert panel(c, "heater")["settings"]["above"] == 50


@pytest.mark.parametrize("ref", ["device", "compare"])
def test_hidden_and_outside_devices_are_refused(settings: Settings, ref: str) -> None:
    with stack(settings) as c:
        switch(c)

        def attempt(dev: str) -> Any:
            if ref == "device":
                return add(c, body(settings={"device": dev, "property": "temperature"}))
            return add(c, body(settings={"compare": {"device": dev, "property": "temperature"}}))

        field = "settings.device" if ref == "device" else "settings.compare.device"
        hide(c, TH)
        r = attempt(TH)
        assert r.status_code == 422 and named(r).startswith(field), r.text
        hide(c, TH, False)
        assert attempt(TH).status_code == 201
        handle(c, "stray", {"temperature": 20}, NOW)
        stray = svc(c).registry.get("stray").id
        r = attempt(stray)
        assert r.status_code == 422 and named(r).startswith(field), r.text


def test_at_most_20_panels_in_a_location(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for i in range(19):
            assert add(c, body(title=f"P{i}")).status_code == 201
        r = add(c, body(title="One too many"))
        assert r.status_code == 422 and named(r).startswith("location_id") and "20" in r.text
        assert add(c, body(title="Porch", location_id="porch")).status_code == 201
        r = put(c, "porch", put_body(title="Porch", location_id="greenhouse"))
        assert r.status_code == 422 and named(r).startswith("location_id")
        assert put(c, "p0", put_body(title="P0 again")).status_code == 200  # same location


@pytest.mark.parametrize(
    "pids", [["heater", "heater"], [], ["heater", "nope"], ["nope"], ["heater", "pump", "pump"]]
)
def test_order_must_list_every_panel_of_the_location_once(
    settings: Settings, pids: list[str]
) -> None:
    with stack(settings) as c:
        switch(c)
        add(c, body())
        add(c, body(title="Porch", location_id="porch"))
        r = order(c, "greenhouse", pids)
        assert r.status_code == 422 and named(r).startswith("ids"), r.text
        r = order(c, "greenhouse", ["heater", "porch"])  # another location's panel
        assert r.status_code == 422
        assert ids(c, location="greenhouse") == ["heater", "pump"]


def test_order_refuses_unknown_fields(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        url = "/api/v1/locations/greenhouse/panel-order"
        r = c.put(url, json={"ids": ["heater"], "extra": 1}, headers=H)
        assert r.status_code == 422 and named(r) == "extra"


# ---------------------------------------------------------------- refusals (criterion 13)
def routes() -> list[tuple[str, str, dict[str, Any] | None, bool]]:
    """(method, url, body, admin only)."""
    return [
        ("GET", "/api/v1/panels", None, False),
        ("GET", "/api/v1/panels/heater", None, False),
        ("GET", "/api/v1/panels/heater/summary", None, False),
        ("GET", "/api/v1/panels/heater/cycles", None, False),
        ("GET", "/api/v1/panels/heater/cycles/daily", None, False),
        ("POST", "/api/v1/panels", body(), True),
        ("PUT", "/api/v1/panels/heater", put_body(), True),
        ("DELETE", "/api/v1/panels/heater", None, True),
        ("PUT", "/api/v1/locations/greenhouse/panel-order", {"ids": ["heater"]}, True),
    ]


def test_no_identity_is_401(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, _ in routes():
            r = c.request(method, url, json=b, headers={**H, "X-Test-User": ""})
            assert r.status_code == 401, (method, url, r.status_code)
        assert ids(c) == ["heater"]


def test_unlisted_user_is_403(settings: Settings) -> None:
    with stack(settings) as c:
        for method, url, b, _ in routes():
            r = c.request(method, url, json=b, headers={**H, "X-Test-User": "nobody@example.com"})
            assert r.status_code == 403, (method, url, r.status_code)


@pytest.mark.parametrize("who", [VIEWER, OPERATOR])
def test_admin_routes_refuse_viewers_and_operators(settings: Settings, who: dict[str, str]) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, admin in routes():
            r = c.request(method, url, json=b, headers=who)
            assert r.status_code == (403 if admin else 200), (method, url, r.status_code)
        assert ids(c) == ["heater"]


def test_writes_need_the_csrf_header(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        for method, url, b, _ in routes():
            if method == "GET":
                continue
            r = c.request(method, url, json=b)
            assert r.status_code == 403, (method, url, r.status_code)
        assert ids(c) == ["heater"]
        assert panel(c, "heater")["settings"]["above"] == 50


# ---------------------------------------------------------------- removed (criterion 14)
def test_device_panel_routes_are_removed(settings: Settings) -> None:
    with stack(settings) as c:
        switch(c)
        paths = c.get("/api/v1/openapi.json").json()["paths"]
        assert not [p for p in paths if p.startswith("/api/v1/devices/") and "panel" in p]
        schemas = c.get("/api/v1/openapi.json").json()["components"]["schemas"]
        assert "panels" not in schemas["DeviceOut"]["properties"]
        assert "panels" not in c.get(f"/api/v1/devices/{PLUG}").json()
        for method, url, b in [
            ("GET", f"/api/v1/devices/{PLUG}/panels/heater/cycles", None),
            ("GET", f"/api/v1/devices/{PLUG}/panels/heater/cycles/daily", None),
            ("POST", f"/api/v1/devices/{PLUG}/panels", body()),
            ("PUT", f"/api/v1/devices/{PLUG}/panels/heater", put_body()),
            ("DELETE", f"/api/v1/devices/{PLUG}/panels/heater", None),
            ("PUT", f"/api/v1/devices/{PLUG}/panel-order", {"ids": ["heater"]}),
        ]:
            r = c.request(method, url, json=b, headers=H)
            assert r.status_code == 404, (method, url, r.status_code)
