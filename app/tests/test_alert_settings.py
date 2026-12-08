# SPDX-License-Identifier: Apache-2.0
"""The `alerts` area's switch, settings and rules (docs/specs/alerts-switch.md)."""

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.storage.tables import alert_state, audit_log
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

T = "zigbee2mqtt"
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
GH = "zigbee:0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "zigbee:0xa4c1380000000002"  # outdoor_th
H = {"X-Requested-With": "sensable"}
COLD = {
    "name": "Greenhouse too cold",
    "match": {"location": "greenhouse"},
    "property": "temperature",
    "below": 4,
    "hysteresis": 1,
    "for": "10m",
    "repeat": "1h",
}


def _cfg(rules: list[dict[str, Any]] | None = None, **alerts: Any) -> SiteConfig:
    return site_config(alerts={"rules": [COLD] if rules is None else rules, **alerts})


@contextmanager
def _stack(
    settings: Settings, cfg: SiteConfig | None = None, *, devices: bool = True
) -> Iterator[TestClient]:
    app = create_app(settings, cfg or _cfg(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        if devices:
            feed(c, f"{T}/bridge/devices", bridge_devices())
        yield c


def _svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def _events(c: TestClient) -> list[Any]:
    events: list[Any] = []

    async def capture(ev: Any) -> None:
        events.append(ev)

    _svc(c).alerts.listeners = [capture]
    return events


def _temp(c: TestClient, v: float, at: datetime, dev: str = "greenhouse_th") -> None:
    c.portal.call(_svc(c).transports.handle, f"{T}/{dev}", f'{{"temperature": {v}}}'.encode(), at)


def _switch(c: TestClient) -> dict[str, Any]:
    r = c.post("/api/v1/alerts/import", headers=H)
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    return body


def _level(on: bool, value: float | None) -> dict[str, Any]:
    return {"on": on, "value": value}


def _rule(**over: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "name": "Greenhouse heat",
        "device": None,
        "location": "greenhouse",
        "property": "temperature",
        "direction": "above",
        "levels": {
            "info": _level(True, 25),
            "warning": _level(True, 30),
            "critical": _level(True, 35),
        },
        "hysteresis": 1,
        "hold": "0s",
        "repeat": None,
    }
    body.update(over)
    return body


def _add(c: TestClient, **over: Any) -> dict[str, Any]:
    r = c.post("/api/v1/alert-rules", json=_rule(**over), headers=H)
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


def _mute(c: TestClient, ids: list[str]) -> int:
    prefs = c.get("/api/v1/me").json()["prefs"]
    body = {**prefs, "push": {**prefs["push"], "muted_rules": ids}}
    return c.put("/api/v1/me/preferences", json=body, headers=H).status_code


def _audits(c: TestClient, prefix: str) -> list[dict[str, Any]]:
    async def go() -> list[dict[str, Any]]:
        async with _svc(c).storage.engine.connect() as conn:
            rows = await conn.execute(select(audit_log).order_by(audit_log.c.id))
            return [dict(r) for r in rows.mappings() if r["action"].startswith(prefix)]

    return c.portal.call(go)


# ---------------------------------------------------------------- the switch
def test_the_import_preview_copies_the_file_as_behavior_2_says(settings: Settings) -> None:
    rules = [
        {**COLD, "repeat": "0s"},
        {"name": "Humid", "severity": "info", "property": "humidity", "above": 90},
        {"name": "Lost", "match": {"device": "no_such_device"}, "property": "x", "above": 1},
        {
            "name": "Porch sensor",
            "match": {"device": "outdoor_th", "location": "porch"},
            "property": "temperature",
            "above": 40,
        },
        {"name": "x" * 90, "id": "long-name", "property": "temperature", "above": 50},
        {"name": "Endless", "property": "temperature", "above": float("inf")},
    ]
    cfg = _cfg(
        rules,
        defaults={"stale_after": "0s", "battery_low": None, "repeat": "6h"},
        max_notifications_per_hour=2000,
    )
    with _stack(settings, cfg) as c:
        r = c.get("/api/v1/alerts/import")
        assert r.status_code == 200, r.text
        got = r.json()
    s = got["settings"]
    assert s["offline"] == {"on": True, "severity": "warning"}
    assert s["stale"] == {"on": True, "severity": "warning", "after": None}
    assert s["battery_low"] == {
        "on": False,
        "severity": "info",
        "percent": 20,
        "hysteresis": 5,
        "repeat": "1d",
    }
    assert s["repeat"] == "6h"
    assert s["max_notifications_per_hour"] == 1000
    by_id = {r["id"]: r for r in got["rules"]}
    cold = by_id["greenhouse-too-cold"]
    assert cold["direction"] == "below" and cold["repeat"] is None and cold["hold"] == "10m"
    assert cold["levels"] == {
        "info": _level(False, None),
        "warning": _level(True, 4),
        "critical": _level(False, None),
    }
    assert by_id["humid"]["levels"]["info"] == _level(True, 90)
    assert by_id["lost"]["device"] == "no_such_device"
    assert by_id["porch-sensor"]["device"] == OUTDOOR
    assert by_id["porch-sensor"]["location"] == "porch"
    assert by_id["long-name"]["name"] == "x" * 60
    assert "endless" not in by_id
    assert got["unresolved"] == ["lost"]
    assert {(a["rule"], a["field"]) for a in got["adjusted"]} >= {
        ("long-name", "name"),
        (None, "max_notifications_per_hour"),
    }
    assert [d["rule"] for d in got["dropped"]] == ["endless"]


def test_a_rule_whose_location_is_not_in_sensable_is_dropped(settings: Settings) -> None:
    with _stack(settings) as c:
        assert c.post("/api/v1/locations/import", headers=H).status_code == 200
    shed = {"name": "Shed cold", "match": {"location": "shed"}, "property": "t", "below": 0}
    cfg = site_config(
        locations=[
            {"id": "greenhouse", "name": "Greenhouse"},
            {"id": "porch", "name": "Porch"},
            {"id": "shed", "name": "Shed"},
        ],
        alerts={"rules": [COLD, shed]},
    )
    with _stack(settings, cfg) as c:
        got = c.get("/api/v1/alerts/import").json()
    assert [d["rule"] for d in got["dropped"]] == ["shed-cold"]


def test_the_switch_copies_everything_once_and_keeps_firing_alerts(settings: Settings) -> None:
    with _stack(settings) as c:
        _temp(c, 2, T0)
        c.portal.call(_svc(c).alerts.tick, T0 + timedelta(minutes=11))
        assert [a["state"] for a in c.get("/api/v1/alerts").json()] == ["firing"]
        body = _switch(c)
        assert body["source"] == "database"
        assert [r["id"] for r in body["rules"]] == ["greenhouse-too-cold"]
        alerts = c.get("/api/v1/alerts").json()
        assert [(a["state"], a["severity"]) for a in alerts] == [("firing", "warning")]
        assert len(_audits(c, "alerts.import")) == 1
        assert c.post("/api/v1/alerts/import", headers=H).status_code == 409
        assert c.get("/api/v1/alerts/import").status_code == 409
        assert c.get("/api/v1/site").json()["alerts_source"] == "database"


def test_a_dropped_rules_firing_alert_resolves_at_the_switch(settings: Settings) -> None:
    hot = {
        "name": "Hot",
        "match": {"location": "greenhouse"},
        "property": "temperature",
        "above": 30,
    }
    with _stack(settings, _cfg([COLD, hot])) as c:
        _temp(c, 31, T0)
        events = _events(c)
        svc = _svc(c)
        # Stand in for a file rule the switch drops: its threshold cannot be copied.
        svc.alerts.conf.cfg.alerts.rules[1].above = float("inf")
        _switch(c)
        assert [(e.rule.id, e.kind) for e in events] == [("hot", "resolved")]
        assert c.get("/api/v1/alerts").json() == []


def test_two_concurrent_switches_leave_one_switch(settings: Settings) -> None:
    with _stack(settings) as c:
        admin = _svc(c).alert_admin

        async def both() -> list[Any]:
            return await asyncio.gather(
                admin.import_("admin@example.com"),
                admin.import_("admin@example.com"),
                return_exceptions=True,
            )

        results = c.portal.call(both)
        assert sum(isinstance(r, Exception) for r in results) == 1
        assert len(_audits(c, "alerts.import")) == 1


def test_after_the_switch_the_file_changes_nothing(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    with _stack(settings) as c:
        _switch(c)
        r = c.patch(
            "/api/v1/alerts/settings",
            json={
                "max_notifications_per_hour": 7,
                "stale": {"on": True, "severity": "warning", "after": "3h"},
            },
            headers=H,
        )
        assert r.status_code == 200, r.text
    changed = _cfg(
        [{**COLD, "below": 10}],
        defaults={"stale_after": "1h", "offline": False},
        max_notifications_per_hour=99,
    )
    caplog.set_level(logging.WARNING)
    with _stack(settings, changed) as c:
        svc = _svc(c)
        assert any("alerts section of config/sensable.yaml" in m for m in caplog.messages)
        rules = c.get("/api/v1/alerts/settings").json()["rules"]
        assert rules[0]["levels"]["warning"]["value"] == 4
        assert svc.alerts.conf.cap == 7
        assert c.get("/api/v1/site").json()["stale_after_default"] == "3h"
        assert svc.panels.ctx.stale(svc.registry.by_id[OUTDOOR]) == timedelta(hours=3)
        assert svc.alerts.builtin["offline"] in svc.alerts.listed_rules()


# ---------------------------------------------------------------- settings
def test_the_built_ins_follow_their_settings(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        assert [(e.rule.id, e.kind, e.severity) for e in events] == [
            ("offline", "fired", "warning")
        ]
        r = c.patch(
            "/api/v1/alerts/settings",
            json={"offline": {"on": True, "severity": "critical"}},
            headers=H,
        )
        assert r.status_code == 200, r.text
        assert [a["severity"] for a in c.get("/api/v1/alerts").json()] == ["critical"]
        assert len(events) == 1  # a new severity is no event
        c.patch(
            "/api/v1/alerts/settings",
            json={"offline": {"on": False, "severity": "critical"}},
            headers=H,
        )
        assert [(e.kind, e.severity) for e in events[1:]] == [("resolved", "critical")]
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "online"})
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        assert len(events) == 2

        battery = {
            "on": True,
            "severity": "warning",
            "percent": 50,
            "hysteresis": 5,
            "repeat": "1d",
        }
        c.patch("/api/v1/alerts/settings", json={"battery_low": battery}, headers=H)
        c.portal.call(_svc(c).transports.handle, f"{T}/outdoor_th", b'{"battery": 40}', T0)
        assert (events[-1].rule.id, events[-1].kind, events[-1].severity) == (
            "battery-low",
            "fired",
            "warning",
        )


def test_blanking_the_default_stale_after_ends_stale_alerts(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        c.portal.call(_svc(c).transports.handle, f"{T}/outdoor_th", b'{"battery": 90}', T0)
        c.portal.call(_svc(c).alerts.tick, T0 + timedelta(hours=3))
        assert ("stale", "fired") in [(e.rule.id, e.kind) for e in events]
        stale = {"on": True, "severity": "warning", "after": None}
        assert (
            c.patch("/api/v1/alerts/settings", json={"stale": stale}, headers=H).status_code == 200
        )
        assert ("stale", "resolved") in [(e.rule.id, e.kind) for e in events]


def test_with_stale_off_panels_and_the_site_keep_the_default(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        stale = {"on": False, "severity": "warning", "after": "2h"}
        c.patch("/api/v1/alerts/settings", json={"stale": stale}, headers=H)
        assert c.get("/api/v1/site").json()["stale_after_default"] == "2h"
        svc = _svc(c)
        assert svc.panels.ctx.stale(svc.registry.by_id[OUTDOOR]) == timedelta(hours=2)
        events = _events(c)
        c.portal.call(_svc(c).transports.handle, f"{T}/outdoor_th", b'{"battery": 90}', T0)
        c.portal.call(_svc(c).alerts.tick, T0 + timedelta(hours=3))
        assert events == []


def test_settings_changes_are_audited_once_per_request(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        c.patch(
            "/api/v1/alerts/settings",
            json={"repeat": "1h", "max_notifications_per_hour": 5},
            headers=H,
        )
        rows = _audits(c, "alerts.settings")
        assert len(rows) == 1
        assert sorted(rows[0]["detail"]) == ["max_notifications_per_hour", "repeat"]


# ---------------------------------------------------------------- rules
def test_rule_changes_apply_without_a_restart(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        rule = _add(c)
        assert rule["id"] == "greenhouse-heat"
        _temp(c, 31, T0)
        assert [(e.kind, e.severity) for e in events] == [("fired", "warning")]
        levels = {**rule["levels"], "warning": _level(False, 30)}
        body = {k: v for k, v in rule.items() if k not in ("id", "device_found")}
        r = c.put(f"/api/v1/alert-rules/{rule['id']}", json={**body, "levels": levels}, headers=H)
        assert r.status_code == 200, r.text
        assert [(e.kind, e.severity) for e in events[1:]] == [("eased", "info")]
        r = c.put(
            f"/api/v1/alert-rules/{rule['id']}", json={**body, "property": "humidity"}, headers=H
        )
        assert [(e.kind, e.severity) for e in events[2:]] == [("resolved", "warning")]


def test_a_rule_with_no_level_on_ends_its_alerts(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        rule = _add(c)
        _temp(c, 31, T0)
        off = {k: _level(False, v["value"]) for k, v in rule["levels"].items()}
        body = {k: v for k, v in rule.items() if k not in ("id", "device_found")}
        c.put(f"/api/v1/alert-rules/{rule['id']}", json={**body, "levels": off}, headers=H)
        assert [e.kind for e in events] == ["fired", "resolved"]
        assert rule["id"] not in [r["id"] for r in c.get("/api/v1/alert-rules").json()]


def test_deleting_a_rule_resolves_its_alerts_and_forgets_them(settings: Settings) -> None:
    from sensable.alerts import ALERTS_FIRING

    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        rule = _add(c)
        _temp(c, 36, T0)
        assert ALERTS_FIRING._value.get() == 1
        assert c.delete(f"/api/v1/alert-rules/{rule['id']}", headers=H).status_code == 204
        assert [e.kind for e in events] == ["fired", "resolved"]
        assert ALERTS_FIRING._value.get() == 0

        async def rows() -> list[Any]:
            async with _svc(c).storage.engine.connect() as conn:
                q = select(alert_state).where(alert_state.c.rule_id == rule["id"])
                return list((await conn.execute(q)).mappings())

        assert c.portal.call(rows) == []
        assert [a["action"] for a in _audits(c, "alert_rule.")] == [
            "alert_rule.add",
            "alert_rule.delete",
        ]


def test_a_new_rule_never_takes_a_used_id(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        rule = _add(c)
        _temp(c, 36, T0)  # fires, so the id is in the event history
        c.delete(f"/api/v1/alert-rules/{rule['id']}", headers=H)
        assert _add(c)["id"] == "greenhouse-heat-2"
        quiet = _add(c, name="Quiet")
        assert _mute(c, [quiet["id"]]) == 200
        c.delete(f"/api/v1/alert-rules/{quiet['id']}", headers=H)
        me = c.get("/api/v1/me").json()
        assert quiet["id"] not in me["prefs"]["push"]["muted_rules"]
        # A page loaded before the delete writes the old id back; it still sticks to nothing new.
        assert _mute(c, [quiet["id"]]) == 200
        assert _add(c, name="Quiet")["id"] == "quiet-2"
        assert _add(c, name="Offline")["id"] == "offline-2"


def test_alert_rules_lists_what_can_be_muted(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        _add(c, name="Zebra")
        _add(
            c,
            name="Aardvark",
            levels={
                "info": _level(True, 1),
                "warning": _level(False, None),
                "critical": _level(False, None),
            },
        )
        battery = {"on": False, "severity": "info", "percent": 20, "hysteresis": 5, "repeat": "1d"}
        c.patch("/api/v1/alerts/settings", json={"battery_low": battery}, headers=H)
        got = [(r["id"], r["severity"]) for r in c.get("/api/v1/alert-rules").json()]
        assert got == [
            ("offline", "warning"),
            ("stale", "warning"),
            ("aardvark", "info"),
            ("greenhouse-too-cold", "warning"),
            ("zebra", "critical"),
        ]


def test_a_user_can_mute_every_rule(settings: Settings) -> None:
    with _stack(settings) as c:
        assert _mute(c, [f"r{i}" for i in range(203)]) == 200


def test_a_rule_whose_device_is_gone_matches_nothing(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        rule = _add(c, device=GH, location=None)
        feed(
            c,
            f"{T}/bridge/devices",
            [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != GH],
        )
        got = {r["id"]: r for r in c.get("/api/v1/alerts/settings").json()["rules"]}
        assert got[rule["id"]]["device_found"] is False
        body = {k: v for k, v in rule.items() if k not in ("id", "device_found")}
        r = c.put(f"/api/v1/alert-rules/{rule['id']}", json={**body, "name": "Renamed"}, headers=H)
        assert r.status_code == 200, r.text


def test_deleting_a_location_a_rule_names_is_refused(settings: Settings) -> None:
    with _stack(settings) as c:
        assert c.post("/api/v1/locations/import", headers=H).status_code == 200
        _switch(c)
        _add(c, location="porch", name="Porch heat")
        r = c.delete("/api/v1/locations/porch", headers=H)
        assert r.status_code == 409
        assert "porch-heat" in r.json()["detail"]


def test_a_rule_write_and_a_location_delete_never_leave_a_dangling_rule(settings: Settings) -> None:
    with _stack(settings) as c:
        assert c.post("/api/v1/locations/import", headers=H).status_code == 200
        _switch(c)
        svc = _svc(c)

        async def race() -> list[Any]:
            return await asyncio.gather(
                svc.alert_admin.add_rule("admin@example.com", _rule(location="porch")),
                svc.locations.delete("admin@example.com", "porch"),
                return_exceptions=True,
            )

        c.portal.call(race)
        locs = {loc["id"] for loc in c.get("/api/v1/site").json()["locations"]}
        named = {r["location"] for r in c.get("/api/v1/alerts/settings").json()["rules"]}
        assert named - {None} <= locs


def test_concurrent_rule_writes_both_land(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        admin = _svc(c).alert_admin

        async def both() -> None:
            await asyncio.gather(
                admin.add_rule("admin@example.com", _rule(name="One")),
                admin.add_rule("admin@example.com", _rule(name="Two")),
            )

        c.portal.call(both)
        names = {r["name"] for r in c.get("/api/v1/alerts/settings").json()["rules"]}
        assert {"One", "Two"} <= names
        assert len(_audits(c, "alert_rule.add")) == 2


def test_a_failed_audit_write_changes_nothing(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        svc = _svc(c)
        real = svc.storage.save_alerts

        async def failing(*args: Any, **kw: Any) -> None:
            kw["audits"] = [("admin@example.com", None, None, None)]  # NOT NULL action
            await real(*args, **kw)

        svc.storage.save_alerts = failing
        with pytest.raises(IntegrityError):
            c.portal.call(svc.alert_admin.add_rule, "admin@example.com", _rule())
        svc.storage.save_alerts = real
        assert [r.id for r in svc.alerts.conf.rules] == ["greenhouse-too-cold"]
        stored = c.portal.call(svc.storage.load_alerts)
        assert [r["id"] for r in stored[1]] == ["greenhouse-too-cold"]


def test_rename_refs_name_database_rules_by_name(settings: Settings) -> None:
    porch = {
        "name": "Porch heat",
        "match": {"device": "outdoor_th"},
        "property": "temperature",
        "above": 40,
    }
    with _stack(settings, _cfg([porch]), devices=False) as c:
        _switch(c)  # no device is known yet, so the rule keeps the name it was written with
        feed(c, f"{T}/bridge/devices", bridge_devices())
        r = c.get(f"/api/v1/devices/{OUTDOOR}/name")
        assert "alert rule Porch heat" in r.json()["name_refs"]


# ---------------------------------------------------------------- refusals
ROUTES = [
    ("get", "/api/v1/alerts/settings", None),
    ("patch", "/api/v1/alerts/settings", {"repeat": "1h"}),
    ("get", "/api/v1/alerts/import", None),
    ("post", "/api/v1/alerts/import", None),
    ("post", "/api/v1/alert-rules", _rule()),
    ("put", "/api/v1/alert-rules/greenhouse-too-cold", _rule()),
    ("delete", "/api/v1/alert-rules/greenhouse-too-cold", None),
]


@pytest.mark.parametrize("who", ["viewer@example.com", "op@example.com"])
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_only_an_admin_may_use_the_alert_routes(
    settings: Settings, who: str, method: str, path: str, body: Any
) -> None:
    with _stack(settings) as c:
        kw: dict[str, Any] = {"headers": {**H, "X-Test-User": who}}
        if body is not None:
            kw["json"] = body
        assert getattr(c, method)(path, **kw).status_code == 403
        assert c.get("/api/v1/alerts/settings").json()["source"] == "config"


@pytest.mark.parametrize(("method", "path", "body"), [r for r in ROUTES if r[0] != "get"])
def test_writes_need_the_csrf_header(settings: Settings, method: str, path: str, body: Any) -> None:
    with _stack(settings) as c:
        kw: dict[str, Any] = {} if body is None else {"json": body}
        assert getattr(c, method)(path, **kw).status_code == 403


@pytest.mark.parametrize(
    ("method", "path", "body"), [r for r in ROUTES[1:] if r[2] or r[0] == "delete"]
)
def test_writes_before_the_switch_are_refused(
    settings: Settings, method: str, path: str, body: Any
) -> None:
    with _stack(settings) as c:
        kw: dict[str, Any] = {"headers": H}
        if body is not None:
            kw["json"] = body
        assert getattr(c, method)(path, **kw).status_code == 409


@pytest.mark.parametrize(
    "over", [{"direction": "sideways"}, {"device": "d" * 65}, {"location": "bad\x07place"}]
)
def test_a_malformed_body_is_422_before_the_switch_too(
    settings: Settings, over: dict[str, Any]
) -> None:
    with _stack(settings) as c:
        r = c.post("/api/v1/alert-rules", json=_rule(**over), headers=H)
        assert r.status_code == 422, r.text


@pytest.mark.parametrize("where", ["hysteresis", "level"])
def test_a_non_finite_number_is_refused(settings: Settings, where: str) -> None:
    body = _rule()
    if where == "hysteresis":
        body["hysteresis"] = float("inf")
    else:
        body["levels"]["critical"] = _level(True, float("inf"))
    with _stack(settings) as c:
        _switch(c)
        raw = json.dumps(body)  # allow_nan: the body carries the literal Infinity
        assert "Infinity" in raw
        r = c.post(
            "/api/v1/alert-rules",
            content=raw,
            headers={**H, "Content-Type": "application/json"},
        )
        assert r.status_code == 422, r.text
        assert len(c.get("/api/v1/alerts/settings").json()["rules"]) == 1


BAD_RULES = [
    {"surprise": 1},
    {"name": ""},
    {"name": "x" * 61},
    {"name": "bad\x07name"},
    {"property": ""},
    {"property": "p" * 65},
    {"direction": "sideways"},
    {"hysteresis": -1},
    {"hysteresis": "NaN"},
    {"hold": "-1m"},
    {"hold": "366d"},
    {"repeat": "30s"},
    {"device": "no_such_device", "location": None},
    {"location": "nowhere"},
    {
        "levels": {
            "info": _level(True, 30),
            "warning": _level(True, 30),
            "critical": _level(False, None),
        }
    },
    {
        "levels": {
            "info": _level(True, 35),
            "warning": _level(True, 30),
            "critical": _level(False, None),
        }
    },
    {
        "levels": {
            "info": _level("yes", 1),
            "warning": _level(False, None),
            "critical": _level(False, None),
        }
    },
    {
        "levels": {
            "info": _level(True, None),
            "warning": _level(False, None),
            "critical": _level(False, None),
        }
    },
    {"levels": {"warning": _level(True, 1)}},
]


@pytest.mark.parametrize("over", BAD_RULES)
def test_a_bad_rule_is_refused(settings: Settings, over: dict[str, Any]) -> None:
    with _stack(settings) as c:
        _switch(c)
        r = c.post("/api/v1/alert-rules", json=_rule(**over), headers=H)
        assert r.status_code == 422, r.text
        assert len(c.get("/api/v1/alerts/settings").json()["rules"]) == 1


BAD_SETTINGS = [
    {"surprise": 1},
    {"repeat": "30s"},
    {"max_notifications_per_hour": 0},
    {"max_notifications_per_hour": 1001},
    {"max_notifications_per_hour": True},
    {"offline": {"on": "yes", "severity": "warning"}},
    {"offline": {"on": True, "severity": "loud"}},
    {"stale": {"on": True, "severity": "warning", "after": "366d"}},
    {
        "battery_low": {
            "on": True,
            "severity": "info",
            "percent": 0,
            "hysteresis": 5,
            "repeat": "1d",
        }
    },
    {
        "battery_low": {
            "on": True,
            "severity": "info",
            "percent": 100,
            "hysteresis": 5,
            "repeat": "1d",
        }
    },
    {
        "battery_low": {
            "on": True,
            "severity": "info",
            "percent": 20,
            "hysteresis": "inf",
            "repeat": "1d",
        }
    },
]


@pytest.mark.parametrize("body", BAD_SETTINGS)
def test_bad_settings_are_refused(settings: Settings, body: dict[str, Any]) -> None:
    with _stack(settings) as c:
        before = _switch(c)["settings"]
        r = c.patch("/api/v1/alerts/settings", json=body, headers=H)
        assert r.status_code == 422, r.text
        assert c.get("/api/v1/alerts/settings").json()["settings"] == before


def test_the_201st_rule_is_refused(settings: Settings) -> None:
    with _stack(settings, _cfg([])) as c:
        _switch(c)
        for i in range(200):
            _add(c, name=f"r{i}")
        r = c.post("/api/v1/alert-rules", json=_rule(name="one too many"), headers=H)
        assert r.status_code == 422


@pytest.mark.parametrize("rule_id", ["no-such-rule", "offline", "stale", "battery-low"])
def test_unknown_and_built_in_ids_are_404(settings: Settings, rule_id: str) -> None:
    with _stack(settings) as c:
        _switch(c)
        assert c.put(f"/api/v1/alert-rules/{rule_id}", json=_rule(), headers=H).status_code == 404
        assert c.delete(f"/api/v1/alert-rules/{rule_id}", headers=H).status_code == 404


# ---------------------------------------------------------------- restarts, edits, battery
def _body(rule: dict[str, Any], **over: Any) -> dict[str, Any]:
    return {**{k: v for k, v in rule.items() if k not in ("id", "device_found")}, **over}


def test_a_restart_keeps_the_alerts_of_a_rule_edited_after_the_switch(settings: Settings) -> None:
    humid = {
        "info": _level(False, None),
        "warning": _level(True, 80),
        "critical": _level(False, None),
    }
    with _stack(settings) as c:
        _switch(c)
        rule = c.get("/api/v1/alerts/settings").json()["rules"][0]
        body = _body(rule, property="humidity", direction="above", hold="0s", levels=humid)
        assert c.put(f"/api/v1/alert-rules/{rule['id']}", json=body, headers=H).status_code == 200
        c.portal.call(_svc(c).transports.handle, f"{T}/greenhouse_th", b'{"humidity": 90}', T0)
        assert [a["rule_id"] for a in c.get("/api/v1/alerts").json()] == [rule["id"]]
    with _stack(settings) as c:
        assert [a["rule_id"] for a in c.get("/api/v1/alerts").json()] == [rule["id"]]
        kinds = [e["kind"] for e in c.get("/api/v1/alert-events").json()["items"]]
        assert kinds == ["fired"]


def test_before_the_switch_settings_answer_the_files_values_as_written(
    settings: Settings,
) -> None:
    long = {"name": "x" * 90, "property": "temperature", "above": 50, "for": "30s"}
    with _stack(settings, _cfg([long])) as c:
        r = c.get("/api/v1/alerts/settings")
        assert r.status_code == 200, r.text
        (rule,) = r.json()["rules"]
        assert (len(rule["name"]), rule["hold"]) == (90, "30s")


def test_a_rule_dropped_at_the_switch_leaves_users_mutes(settings: Settings) -> None:
    endless = {"name": "Endless", "property": "temperature", "above": float("inf")}
    with _stack(settings, _cfg([COLD, endless])) as c:
        assert _mute(c, ["endless", "greenhouse-too-cold"]) == 200
        _switch(c)
        muted = c.get("/api/v1/me").json()["prefs"]["push"]["muted_rules"]
        assert muted == ["greenhouse-too-cold"]


@pytest.mark.parametrize(
    "change",
    [
        {
            "direction": "below",
            "levels": {
                "info": _level(True, 35),
                "warning": _level(True, 33),
                "critical": _level(True, 32),
            },
        },
        {"location": "porch"},
        {"location": None, "device": OUTDOOR},
    ],
)
def test_an_edit_that_unmatches_or_turns_a_rule_round_ends_its_alert(
    settings: Settings, change: dict[str, Any]
) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        rule = _add(c)
        _temp(c, 31, T0)
        r = c.put(f"/api/v1/alert-rules/{rule['id']}", json=_body(rule, **change), headers=H)
        assert r.status_code == 200, r.text
        assert [(e.kind, e.severity) for e in events] == [
            ("fired", "warning"),
            ("resolved", "warning"),
        ]
        assert c.get("/api/v1/alerts").json() == []


def test_an_edit_that_unbreaches_a_pending_alert_ends_it_silently(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        events = _events(c)
        rule = _add(c, hold="10m")
        _temp(c, 31, T0)
        assert [a["state"] for a in c.get("/api/v1/alerts").json()] == ["pending"]
        higher = {s: _level(True, v) for s, v in (("info", 40), ("warning", 45), ("critical", 50))}
        r = c.put(f"/api/v1/alert-rules/{rule['id']}", json=_body(rule, levels=higher), headers=H)
        assert r.status_code == 200, r.text
        assert events == []
        assert c.get("/api/v1/alerts").json() == []


def test_battery_low_follows_its_hysteresis_and_repeat(settings: Settings) -> None:
    with _stack(settings) as c:
        _switch(c)
        battery = {
            "on": True,
            "severity": "warning",
            "percent": 20,
            "hysteresis": 5,
            "repeat": "2h",
        }
        r = c.patch(
            "/api/v1/alerts/settings", json={"battery_low": battery, "repeat": None}, headers=H
        )
        assert r.status_code == 200, r.text
        events = _events(c)
        handle = _svc(c).transports.handle
        c.portal.call(handle, f"{T}/outdoor_th", b'{"battery": 19}', T0)
        c.portal.call(handle, f"{T}/outdoor_th", b'{"battery": 22}', T0 + timedelta(minutes=1))
        c.portal.call(_svc(c).alerts.tick, T0 + timedelta(hours=2, minutes=1))
        c.portal.call(handle, f"{T}/outdoor_th", b'{"battery": 26}', T0 + timedelta(hours=3))
        got = [(e.rule.id, e.kind) for e in events if e.rule.id == "battery-low"]
        assert got == [
            ("battery-low", "fired"),
            ("battery-low", "reminder"),
            ("battery-low", "resolved"),
        ]
