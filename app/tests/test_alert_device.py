# SPDX-License-Identifier: Apache-2.0
"""Alert control per device (docs/specs/alerts-per-device.md)."""

import json
from collections.abc import Iterator
from datetime import datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy.exc import IntegrityError

from sensable.config import Settings
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import bridge_devices, feed
from .test_alert_ack import _beside
from .test_alert_levels import _pushes
from .test_alert_settings import (
    GH,
    OUTDOOR,
    T0,
    H,
    T,
    _add,
    _audits,
    _events,
    _level,
    _rule,
    _stack,
    _svc,
    _switch,
    _temp,
)

PLUG = "zigbee:0x282c020000000003"  # greenhouse_plug, mains powered
HEAT = "greenhouse-heat"
COLD = "greenhouse-too-cold"
ADMIN = "admin@example.com"


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> list[datetime]:
    box = [T0]
    monkeypatch.setattr("sensable.alerts.utcnow", lambda: box[0])
    return box


@pytest.fixture
def c(settings: Settings, clock: list[datetime]) -> Iterator[TestClient]:
    with _stack(settings) as client:
        _switch(client)
        yield client


def _levels(
    info: float | None = None, warning: float | None = None, critical: float | None = None
) -> dict[str, Any]:
    return {
        "info": _level(info is not None, info),
        "warning": _level(warning is not None, warning),
        "critical": _level(critical is not None, critical),
    }


def _put(c: TestClient, rule: str, body: dict[str, Any], dev: str = GH) -> Response:
    return c.put(f"/api/v1/devices/{dev}/alerts/{rule}", json=body, headers=H)


def _ok(c: TestClient, rule: str, body: dict[str, Any], dev: str = GH) -> dict[str, Any]:
    r = _put(c, rule, body, dev)
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _delete(c: TestClient, rule: str, dev: str = GH) -> Response:
    return c.delete(f"/api/v1/devices/{dev}/alerts/{rule}", headers=H)


def _off(c: TestClient, off: bool, dev: str = GH) -> Response:
    return c.patch(f"/api/v1/devices/{dev}/alerts", json={"off": off}, headers=H)


def _get(c: TestClient, dev: str = GH) -> dict[str, Any]:
    r = c.get(f"/api/v1/devices/{dev}/alerts")
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


def _entry(c: TestClient, rule: str, dev: str = GH) -> dict[str, Any]:
    return next(x for x in _get(c, dev)["rules"] if x["id"] == rule)


def _seen(events: list[Any], dev: str | None = None) -> list[tuple[str, str, str, str]]:
    return [
        (e.device.id, e.rule.id, e.kind, e.severity)
        for e in events
        if dev is None or e.device.id == dev
    ]


def _site(c: TestClient, **fields: Any) -> None:
    r = c.patch("/api/v1/alerts/settings", json=fields, headers=H)
    assert r.status_code == 200, r.text


def _available(c: TestClient, name: str, state: str) -> None:
    feed(c, f"{T}/{name}/availability", {"state": state})


def _active(c: TestClient) -> list[tuple[str, str, str]]:
    return sorted(
        (a["device_id"], a["rule_id"], a["severity"]) for a in c.get("/api/v1/alerts").json()
    )


OFFLINE_ON = {"on": True, "severity": "warning"}
OFFLINE_OFF = {"on": False, "severity": "warning"}


# ---------------------------------------------------------------- a rule's override
def test_a_rules_override_off_ends_its_alert_on_that_device_only(c: TestClient) -> None:
    _add(c)
    events = _events(c)
    _temp(c, 31, T0)
    _temp(c, 31, T0, "greenhouse_plug")
    _ok(c, HEAT, {"on": False})
    assert _seen(events) == [
        (GH, HEAT, "fired", "warning"),
        (PLUG, HEAT, "fired", "warning"),
        (GH, HEAT, "resolved", "warning"),
    ]
    _temp(c, 36, T0 + timedelta(minutes=1))
    _temp(c, 36, T0 + timedelta(minutes=1), "greenhouse_plug")
    assert _seen(events)[3:] == [(PLUG, HEAT, "escalated", "critical")]


def test_own_levels_apply_to_the_device_and_others_keep_the_rules(c: TestClient) -> None:
    _add(c)
    events = _events(c)
    _ok(c, HEAT, {"on": True, "levels": _levels(warning=40, critical=45)})
    _temp(c, 31, T0)
    _temp(c, 31, T0, "greenhouse_plug")
    assert _seen(events) == [(PLUG, HEAT, "fired", "warning")]
    for v in (41, 46, 42):
        _temp(c, v, T0)
    assert _seen(events, GH) == [
        (GH, HEAT, "fired", "warning"),
        (GH, HEAT, "escalated", "critical"),
        (GH, HEAT, "eased", "warning"),
    ]
    assert _delete(c, HEAT).status_code == 204
    assert _seen(events, GH)[3:] == [(GH, HEAT, "escalated", "critical")]


def test_a_reminder_names_the_devices_own_threshold(c: TestClient) -> None:
    _add(c, repeat="1h")
    events = _events(c)
    _ok(c, HEAT, {"on": True, "levels": _levels(warning=40)})
    _temp(c, 41, T0)
    c.portal.call(_svc(c).alerts.tick, T0 + timedelta(hours=1))
    assert [(e.kind, e.as_dict()["above"]) for e in events] == [("fired", 40), ("reminder", 40)]


def test_levels_with_none_on_raise_nothing(c: TestClient) -> None:
    _add(c)
    events = _events(c)
    _ok(c, HEAT, {"on": True, "levels": _levels()})
    _temp(c, 40, T0)
    assert _seen(events, GH) == []


def test_events_and_pushes_name_the_devices_own_threshold(c: TestClient) -> None:
    _add(c)
    sent = _pushes(c)
    events = _beside(c)
    _ok(c, HEAT, {"on": True, "levels": _levels(warning=40)})
    _temp(c, 41, T0)
    assert events[-1].as_dict()["above"] == 40
    assert "40" in sent[-1]["body"]


# ---------------------------------------------------------------- a built-in's override
def test_offline_off_for_one_device_and_on_for_another(c: TestClient) -> None:
    events = _events(c)
    _ok(c, "offline", OFFLINE_OFF, GH)
    _available(c, "greenhouse_th", "offline")
    assert _seen(events) == []

    _site(c, offline=OFFLINE_OFF)
    _ok(c, "offline", OFFLINE_ON, PLUG)
    _available(c, "greenhouse_plug", "offline")
    assert _seen(events) == [(PLUG, "offline", "fired", "warning")]

    _ok(c, "offline", {"on": True, "severity": "critical"}, PLUG)
    assert _active(c) == [(PLUG, "offline", "critical")]
    assert len(events) == 1  # a new severity is no event
    _available(c, "outdoor_th", "offline")
    assert len(events) == 1

    _site(c, offline=OFFLINE_ON)
    _ok(c, "offline", {"on": True, "severity": "info"}, GH)
    _available(c, "greenhouse_th", "online")
    _available(c, "greenhouse_th", "offline")
    assert _seen(events, GH)[-1] == (GH, "offline", "fired", "info")


def test_battery_low_fires_at_the_devices_percent(c: TestClient) -> None:
    events = _events(c)
    _ok(c, "battery-low", {"on": True, "percent": 50}, OUTDOOR)
    c.portal.call(_svc(c).transports.handle, f"{T}/outdoor_th", b'{"battery": 40}', T0)
    c.portal.call(_svc(c).transports.handle, f"{T}/greenhouse_th", b'{"battery": 40}', T0)
    assert _seen(events) == [(OUTDOOR, "battery-low", "fired", "info")]
    assert events[0].as_dict()["below"] == 50


def test_a_new_severity_moves_the_level_and_peak_so_the_alert_resolves_at_it(
    c: TestClient,
) -> None:
    events = _events(c)
    _available(c, "greenhouse_th", "offline")
    _ok(c, "offline", {"on": True, "severity": "info"})
    assert _active(c) == [(GH, "offline", "info")]
    _available(c, "greenhouse_th", "online")
    assert _seen(events) == [
        (GH, "offline", "fired", "warning"),
        (GH, "offline", "resolved", "info"),
    ]


def test_a_new_percent_re_evaluates_battery_low_from_its_last_value(c: TestClient) -> None:
    events = _events(c)
    c.portal.call(_svc(c).transports.handle, f"{T}/outdoor_th", b'{"battery": 15}', T0)
    assert _seen(events) == [(OUTDOOR, "battery-low", "fired", "info")]
    _ok(c, "battery-low", {"on": True, "percent": 5}, OUTDOOR)
    assert _seen(events)[-1] == (OUTDOOR, "battery-low", "resolved", "info")


def test_stale_off_for_one_device(c: TestClient) -> None:
    _site(c, stale={"on": True, "severity": "warning", "after": "1h"})
    events = _events(c)
    _ok(c, "stale", {"on": False}, GH)
    _temp(c, 20, T0)
    _temp(c, 20, T0, "outdoor_th")
    c.portal.call(_svc(c).alerts.tick, T0 + timedelta(hours=2))
    assert _seen(events) == [(OUTDOOR, "stale", "fired", "warning")]


# ---------------------------------------------------------------- alerts off for a device
def test_alerts_off_ends_and_silences_a_device_that_stays_listed(c: TestClient) -> None:
    _add(c)
    events = _events(c)
    _ok(c, HEAT, {"on": True, "levels": _levels(warning=30)})
    _temp(c, 31, T0)
    r = _off(c, True)
    assert r.status_code == 200, r.text
    assert r.json()["off"] is True
    assert _seen(events) == [(GH, HEAT, "fired", "warning"), (GH, HEAT, "resolved", "warning")]
    _temp(c, 50, T0)
    _available(c, "greenhouse_th", "offline")
    assert len(events) == 2
    assert GH in [d["id"] for d in c.get("/api/v1/devices").json()["items"]]
    assert _off(c, True).status_code == 200
    assert [a["detail"] for a in _audits(c, "device.alerts")] == [{"off": True}]

    assert _off(c, False).status_code == 200
    events.clear()
    _temp(c, 29, T0)  # below the device's own warning at 30
    assert [e for e in _seen(events, GH) if e[1] == HEAT] == []
    _temp(c, 31, T0)
    assert (GH, HEAT, "warning") in _active(c)


# ---------------------------------------------------------------- offline at re-evaluation
def test_turning_offline_on_raises_it_for_a_device_already_offline(c: TestClient) -> None:
    sent = _pushes(c)
    events = _beside(c)
    _site(c, offline=OFFLINE_OFF)
    _available(c, "greenhouse_plug", "offline")
    assert events == []
    _site(c, offline=OFFLINE_ON)
    assert _seen(events) == [(PLUG, "offline", "fired", "warning")]
    assert [m["title"] for m in sent] == ["Device offline"]

    _site(c, offline=OFFLINE_OFF)
    _ok(c, "offline", OFFLINE_ON, PLUG)
    assert _seen(events)[1:] == [
        (PLUG, "offline", "resolved", "warning"),
        (PLUG, "offline", "fired", "warning"),
    ]


def test_alerts_back_on_raises_offline_and_off_raises_nothing(c: TestClient) -> None:
    events = _events(c)
    _site(c, offline=OFFLINE_OFF)
    _available(c, "greenhouse_plug", "offline")
    _off(c, True, PLUG)
    _site(c, offline=OFFLINE_ON)
    assert events == []
    _off(c, False, PLUG)
    assert _seen(events) == [(PLUG, "offline", "fired", "warning")]


def test_unhiding_an_offline_device_raises_offline(c: TestClient) -> None:
    assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
    events = _events(c)
    _site(c, offline=OFFLINE_OFF)
    _available(c, "greenhouse_plug", "offline")
    hide = c.patch(f"/api/v1/devices/{PLUG}/settings", json={"hidden": True}, headers=H)
    assert hide.status_code == 200, hide.text
    _site(c, offline=OFFLINE_ON)
    assert events == []
    c.patch(f"/api/v1/devices/{PLUG}/settings", json={"hidden": False}, headers=H)
    assert _seen(events) == [(PLUG, "offline", "fired", "warning")]


def test_a_removed_device_raises_nothing(c: TestClient) -> None:
    events = _events(c)
    _site(c, offline=OFFLINE_OFF)
    _available(c, "greenhouse_plug", "offline")
    devices = [d for d in bridge_devices() if zigbee_id(d.get("ieee_address")) != PLUG]
    feed(c, f"{T}/bridge/devices", devices)
    _site(c, offline=OFFLINE_ON)
    assert events == []


def test_a_restart_fires_nothing_new(settings: Settings, clock: list[datetime]) -> None:
    with _stack(settings) as c:
        _switch(c)
        _add(c)
        _available(c, "greenhouse_plug", "offline")
        _ok(c, HEAT, {"on": True, "levels": _levels(warning=40)})
        _temp(c, 41, T0)
        before = c.get("/api/v1/alert-events?limit=100").json()["items"]
        assert len(before) == 2
        active = _active(c)
    with _stack(settings) as c:
        assert c.get("/api/v1/alert-events?limit=100").json()["items"] == before
        assert _active(c) == active
        assert _entry(c, HEAT)["override"]["levels"] == _levels(warning=40)


# ---------------------------------------------------------------- acknowledgement
def test_an_acknowledgement_lasts_across_an_override_change_below_critical(
    c: TestClient,
) -> None:
    _add(c)
    _temp(c, 31, T0)
    ack = {"rule_id": HEAT, "device_id": GH, "for": None}
    assert c.post("/api/v1/alerts/ack", json=ack, headers=H).status_code == 200
    _ok(c, HEAT, {"on": True, "levels": _levels(info=25, warning=28, critical=40)})
    listed = next(a for a in c.get("/api/v1/alerts").json() if a["rule_id"] == HEAT)
    assert listed["acknowledged"] is not None
    _ok(c, HEAT, {"on": True, "levels": _levels(info=25, warning=28, critical=30)})
    listed = next(a for a in c.get("/api/v1/alerts").json() if a["rule_id"] == HEAT)
    assert (listed["severity"], listed["acknowledged"]) == ("critical", None)

    _temp(c, 31, T0, "greenhouse_plug")
    ack = {"rule_id": HEAT, "device_id": PLUG, "for": None}
    assert c.post("/api/v1/alerts/ack", json=ack, headers=H).status_code == 200
    _ok(c, HEAT, {"on": False}, PLUG)
    assert (PLUG, HEAT) not in [(d, r) for d, r, _ in _active(c)]
    _ok(c, HEAT, {"on": True}, PLUG)
    _temp(c, 31, T0 + timedelta(minutes=1), "greenhouse_plug")
    listed = next(a for a in c.get("/api/v1/alerts").json() if a["device_id"] == PLUG)
    assert listed["acknowledged"] is None


# ---------------------------------------------------------------- the mute list
def test_alert_rules_lists_a_built_in_on_only_for_a_device(c: TestClient) -> None:
    _site(c, offline=OFFLINE_OFF)
    assert "offline" not in [r["id"] for r in c.get("/api/v1/alert-rules").json()]
    _ok(c, "offline", OFFLINE_ON, PLUG)
    assert "offline" in [r["id"] for r in c.get("/api/v1/alert-rules").json()]


# ---------------------------------------------------------------- rule changes
def test_deleting_a_rule_deletes_its_overrides(c: TestClient) -> None:
    _add(c)
    _ok(c, HEAT, {"on": False})
    assert c.delete(f"/api/v1/alert-rules/{HEAT}", headers=H).status_code == 204
    assert HEAT not in [x["id"] for x in _get(c)["rules"]]
    assert _audits(c, "alert_rule.delete")[-1]["detail"] == {"overrides_deleted": [GH]}
    assert c.portal.call(_svc(c).storage.load_device_alerts) == {}
    _add(c, name="Other")
    assert c.delete("/api/v1/alert-rules/other", headers=H).status_code == 204
    assert _audits(c, "alert_rule.delete")[-1]["detail"] is None


@pytest.mark.parametrize("change", ["direction", "property"])
def test_changing_a_rules_direction_or_property_clears_override_levels(
    c: TestClient, change: str
) -> None:
    _add(c)
    _ok(c, HEAT, {"on": False, "levels": _levels(warning=40)})
    over = (
        {"direction": "below", "levels": _levels(info=10, warning=5, critical=0)}
        if change == "direction"
        else {"property": "humidity"}
    )
    r = c.put(f"/api/v1/alert-rules/{HEAT}", json=_rule(**over), headers=H)
    assert r.status_code == 200, r.text
    assert _entry(c, HEAT)["override"] == {
        "on": False,
        "severity": None,
        "percent": None,
        "levels": None,
    }
    assert _audits(c, "alert_rule.update")[-1]["detail"]["overrides_cleared"] == [GH]
    r = c.put(f"/api/v1/alert-rules/{HEAT}", json=_rule(**over, name="Renamed"), headers=H)
    assert "overrides_cleared" not in _audits(c, "alert_rule.update")[-1]["detail"]


def test_a_device_moved_out_of_a_rules_location_keeps_its_override(c: TestClient) -> None:
    assert c.post("/api/v1/locations/import", headers=H).status_code == 200
    _add(c)
    _ok(c, HEAT, {"on": False})
    r = c.put(f"/api/v1/devices/{GH}/location", json={"location": "porch"}, headers=H)
    assert r.status_code == 200, r.text
    entry = _entry(c, HEAT)
    assert (entry["applies"], entry["override"]["on"]) == (False, False)
    assert _put(c, HEAT, {"on": True}).status_code == 409
    assert _delete(c, HEAT).status_code == 204


# ---------------------------------------------------------------- reading and auditing
def test_get_lists_built_ins_then_matching_rules_then_the_rest(c: TestClient) -> None:
    _add(c)
    _add(c, name="Porch heat", location="porch")
    _add(c, name="Plug only", location=None, device=PLUG)
    assert c.post("/api/v1/locations/import", headers=H).status_code == 200
    _ok(c, "porch-heat", {"on": False}, OUTDOOR)
    c.put(f"/api/v1/devices/{OUTDOOR}/location", json={"location": "greenhouse"}, headers=H)
    body = _get(c, OUTDOOR)
    assert body["off"] is False
    assert [(x["id"], x["applies"]) for x in body["rules"]] == [
        ("offline", True),
        ("stale", True),
        ("battery-low", True),
        (HEAT, True),
        (COLD, True),
        ("porch-heat", False),
    ]
    heat = body["rules"][3]
    assert heat["name"] == "Greenhouse heat"
    assert (heat["kind"], heat["property"], heat["direction"]) == (
        "threshold",
        "temperature",
        "above",
    )
    assert heat["site"] == {
        "on": True,
        "severity": None,
        "percent": None,
        "after": None,
        "levels": _levels(info=25, warning=30, critical=35),
    }
    assert heat["override"] is None
    battery = body["rules"][2]
    assert battery["site"] == {
        "on": True,
        "severity": "info",
        "percent": 20,
        "after": None,
        "levels": None,
    }
    site = c.get("/api/v1/alerts/settings").json()["settings"]
    assert body["rules"][1]["site"]["after"] == site["stale"]["after"] == "2h"
    assert "battery-low" not in [x["id"] for x in _get(c, PLUG)["rules"]]

    _off(c, True, OUTDOOR)
    assert _get(c, OUTDOOR)["rules"][3]["applies"] is True


def test_each_write_is_audited_sends_site_and_answers_the_device(c: TestClient) -> None:
    _add(c)
    sent: list[str] = []
    bus = _svc(c).bus
    real = bus.publish

    def publish(event: str, data: dict[str, Any]) -> None:
        sent.append(event)
        real(event, data)

    bus.publish = publish
    out = _ok(c, HEAT, {"on": True, "levels": _levels(warning=40)})
    assert next(x for x in out["rules"] if x["id"] == HEAT)["override"]["levels"] == _levels(
        warning=40
    )
    _ok(c, HEAT, {"on": True, "levels": _levels(warning=40)})
    assert _delete(c, HEAT).status_code == 204
    assert _off(c, True).status_code == 200
    assert _off(c, True).status_code == 200
    rows = [(a["actor"], a["action"], a["target"], a["detail"]) for a in _audits(c, "")]
    override = {"on": True, "severity": None, "percent": None, "levels": _levels(warning=40)}
    assert rows[-4:] == [
        (ADMIN, "alert_override.set", f"{GH}|{HEAT}", override),
        (ADMIN, "alert_override.set", f"{GH}|{HEAT}", override),
        (ADMIN, "alert_override.delete", f"{GH}|{HEAT}", None),
        (ADMIN, "device.alerts", GH, {"off": True}),
    ]
    assert sent.count("site") == 4


@pytest.mark.parametrize("write", ["set_override", "delete_override", "set_off"])
def test_a_failed_audit_write_changes_nothing(c: TestClient, write: str) -> None:
    _add(c)
    _ok(c, HEAT, {"on": False})
    svc = _svc(c)
    before = c.portal.call(svc.storage.load_device_alerts)
    real = svc.storage.save_device_alerts

    async def failing(*args: Any, **kw: Any) -> None:
        await real(*args[:-1], (ADMIN, None, None, None))  # NOT NULL action

    svc.storage.save_device_alerts = failing
    admin, dev = svc.alert_admin, svc.registry.get(GH)
    call: dict[str, tuple[Any, ...]] = {
        "set_override": (admin.set_override, ADMIN, dev, HEAT, {"on": True}),
        "delete_override": (admin.delete_override, ADMIN, dev, HEAT),
        "set_off": (admin.set_off, ADMIN, dev, True),
    }
    with pytest.raises(IntegrityError):
        c.portal.call(*call[write])
    svc.storage.save_device_alerts = real
    assert _entry(c, HEAT)["override"]["on"] is False
    assert _get(c)["off"] is False
    assert c.portal.call(svc.storage.load_device_alerts) == before


def test_a_failed_rule_delete_keeps_its_overrides(c: TestClient) -> None:
    _add(c)
    _ok(c, HEAT, {"on": False})
    svc = _svc(c)
    before = c.portal.call(svc.storage.load_device_alerts)
    real = svc.storage.save_alerts

    async def failing(*args: Any, **kw: Any) -> None:
        await real(*args, **{**kw, "audits": [(ADMIN, None, None, None)]})  # NOT NULL action

    svc.storage.save_alerts = failing
    with pytest.raises(IntegrityError):
        c.portal.call(svc.alert_admin.delete_rule, ADMIN, HEAT)
    svc.storage.save_alerts = real
    assert c.portal.call(svc.storage.load_device_alerts) == before
    assert _entry(c, HEAT)["override"]["on"] is False


def test_settings_are_kept_by_device_id_whatever_name_the_path_gives(c: TestClient) -> None:
    _add(c)
    _ok(c, HEAT, {"on": False}, "greenhouse_th")
    assert _off(c, True, "greenhouse_th").status_code == 200
    assert set(c.portal.call(_svc(c).storage.load_device_alerts)) == {GH}
    renamed = [
        {**d, "friendly_name": "gh_sensor"} if zigbee_id(d.get("ieee_address")) == GH else d
        for d in bridge_devices()
    ]
    feed(c, f"{T}/bridge/devices", renamed)
    out = _get(c, "gh_sensor")
    assert out["off"] is True
    assert next(x for x in out["rules"] if x["id"] == HEAT)["override"]["on"] is False


# ---------------------------------------------------------------- refusals
ROUTES = [
    ("get", f"/api/v1/devices/{GH}/alerts", None),
    ("patch", f"/api/v1/devices/{GH}/alerts", {"off": True}),
    ("put", f"/api/v1/devices/{GH}/alerts/offline", {"on": False}),
    ("delete", f"/api/v1/devices/{GH}/alerts/offline", None),
]
WRITES = [r for r in ROUTES if r[0] != "get"]


def _call(c: TestClient, method: str, path: str, body: Any, **headers: str) -> Response:
    kw: dict[str, Any] = {"headers": {**H, **headers, "Content-Type": "application/json"}}
    if body is not None:
        kw["content"] = json.dumps(body)  # allow_nan: a body may carry the literal Infinity
    return c.request(method.upper(), path, **kw)


@pytest.mark.parametrize("who", ["viewer@example.com", "op@example.com"])
@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_only_an_admin_may_use_the_routes(
    c: TestClient, who: str, method: str, path: str, body: Any
) -> None:
    r = _call(c, method, path, {"bad": 1} if body is not None else None, **{"X-Test-User": who})
    assert r.status_code == 403, r.text
    assert _get(c)["off"] is False


@pytest.mark.parametrize(("method", "path", "body"), WRITES)
def test_writes_need_the_csrf_header(c: TestClient, method: str, path: str, body: Any) -> None:
    kw: dict[str, Any] = {"json": body} if body is not None else {}
    r = c.request(method.upper(), path, **kw)
    assert r.status_code == 403
    assert r.json()["detail"] == "CSRF check failed"


@pytest.mark.parametrize(("method", "path", "body"), ROUTES)
def test_every_route_is_refused_before_the_switch(
    settings: Settings, method: str, path: str, body: Any
) -> None:
    with _stack(settings) as c:
        r = _call(c, method, path, body)
        assert r.status_code == 409, r.text
        if body is not None:
            assert _call(c, method, path, {**body, "bad": 1}).status_code == 422


BAD_BODIES = [
    ("patch", {}),
    ("patch", {"off": "yes"}),
    ("patch", {"off": None}),
    ("patch", {"off": True, "extra": 1}),
    ("put", {}),
    ("put", {"on": 1}),
    ("put", {"on": True, "severity": "loud"}),
    ("put", {"on": True, "percent": 0}),
    ("put", {"on": True, "percent": 100}),
    ("put", {"on": True, "percent": "NaN"}),
    ("put", {"on": True, "levels": _levels(warning=float("inf"))}),
    ("put", {"on": True, "levels": {**_levels(), "warning": {"on": True, "value": None}}}),
    ("put", {"on": True, "extra": 1}),
]


@pytest.mark.parametrize(("method", "body"), BAD_BODIES)
def test_a_malformed_body_is_422(c: TestClient, method: str, body: Any) -> None:
    path = f"/api/v1/devices/{GH}/alerts" + ("/battery-low" if method == "put" else "")
    r = _call(c, method, path, body)
    assert r.status_code == 422, r.text
    assert _get(c)["off"] is False
    assert _entry(c, "battery-low")["override"] is None


def test_unknown_hidden_and_unlisted_devices(c: TestClient) -> None:
    for method, path, body in ROUTES:
        unknown = path.replace(GH, "0xdeadbeef00000000")
        assert _call(c, method, unknown, body).status_code == 404
    _temp(c, 20, T0, "mystery")  # a device Zigbee2MQTT does not list
    mystery = next(d for d in _svc(c).registry.by_id.values() if d.friendly_name == "mystery")
    for method, path, body in ROUTES:
        r = _call(c, method, path.replace(GH, mystery.id), body)
        assert r.status_code == 409, r.text
    assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
    c.patch(f"/api/v1/devices/{GH}/settings", json={"hidden": True}, headers=H)
    for method, path, body in ROUTES:
        assert _call(c, method, path, body).status_code == 404


def test_unknown_rules_unmatched_rules_and_absent_overrides(c: TestClient) -> None:
    _add(c)
    assert _put(c, "no-such-rule", {"on": False}).status_code == 404
    assert _put(c, HEAT, {"on": False}, OUTDOOR).status_code == 409
    assert _put(c, "battery-low", {"on": False}, PLUG).status_code == 409
    assert _delete(c, HEAT).status_code == 404
    assert _delete(c, "offline").status_code == 404
    assert _get(c, OUTDOOR)["rules"][-1]["id"] != HEAT


WRONG_KIND = [
    ("offline", {"on": True, "levels": _levels(warning=1)}),
    ("offline", {"on": True, "percent": 30}),
    ("stale", {"on": True, "percent": 30}),
    (HEAT, {"on": True, "severity": "warning"}),
    (HEAT, {"on": True, "percent": 30}),
    (HEAT, {"on": True, "levels": _levels(info=30, warning=20)}),
]


@pytest.mark.parametrize(("rule", "body"), WRONG_KIND)
def test_a_field_of_the_wrong_kind_or_disordered_levels_is_422(
    c: TestClient, rule: str, body: dict[str, Any]
) -> None:
    _add(c)
    r = _put(c, rule, body)
    assert r.status_code == 422, r.text
    assert _entry(c, rule)["override"] is None


def test_refusals_come_in_the_threat_models_order(settings: Settings) -> None:
    bad = {"on": "x"}
    with _stack(settings) as c:
        viewer = {"X-Test-User": "viewer@example.com"}
        path = "/api/v1/devices/0xdeadbeef00000000/alerts/no-such-rule"
        assert _call(c, "put", path, bad, **viewer).status_code == 403
        assert _call(c, "put", path, bad).status_code == 422
        no_value = {**_levels(), "warning": {"on": True, "value": None}}
        assert _call(c, "put", path, {"on": True, "levels": no_value}).status_code == 422
        assert _call(c, "put", path, {"on": True}).status_code == 409
        _switch(c)
        assert _call(c, "put", path, {"on": True}).status_code == 404
        assert _put(c, "no-such-rule", {"on": True}).status_code == 404
        r = _put(c, "offline", {"on": True, "percent": 30})
        assert r.status_code == 422
