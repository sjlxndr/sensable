# SPDX-License-Identifier: Apache-2.0
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import BUILTIN_RULE_IDS, Settings, SiteConfig
from sensable.push import Notifier
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

T = "zigbee2mqtt"
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
GH = "zigbee:0xa4c1380000000001"


def _setup(client: TestClient) -> tuple[Any, list[Any]]:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    svc = client.app.state.svc  # type: ignore[attr-defined]
    events: list[Any] = []

    async def capture(ev: Any) -> None:
        events.append(ev)

    svc.alerts.listeners = [capture]
    return svc, events


def _temp(client: TestClient, svc: Any, v: float, at: datetime) -> None:
    client.portal.call(
        svc.transports.handle,
        f"{T}/greenhouse_th",
        f'{{"temperature": {v}, "battery": 90}}'.encode(),
        at,
    )


def test_hold_then_fire_then_hysteresis(client: TestClient) -> None:
    svc, events = _setup(client)
    _temp(client, svc, 3.5, T0)  # breach -> pending (for: 10m)
    assert events == [] and svc.alerts.active()[0]["state"] == "pending"
    _temp(client, svc, 3.4, T0 + timedelta(minutes=5))
    assert events == []
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=11))  # held long enough
    assert [e.kind for e in events] == ["fired"]
    _temp(client, svc, 4.5, T0 + timedelta(minutes=15))  # above 4 but inside hysteresis band
    assert [e.kind for e in events] == ["fired"]
    _temp(client, svc, 5.1, T0 + timedelta(minutes=20))  # cleared (>= 4 + 1)
    assert [e.kind for e in events] == ["fired", "resolved"]
    assert svc.alerts.active() == []


def test_pending_cancelled_without_event(client: TestClient) -> None:
    svc, events = _setup(client)
    _temp(client, svc, 3.0, T0)
    _temp(client, svc, 6.0, T0 + timedelta(minutes=2))
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=30))
    assert events == []


def test_repeat_reminder(client: TestClient) -> None:
    svc, events = _setup(client)
    _temp(client, svc, 2.0, T0)
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=10))
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=30))
    assert [e.kind for e in events] == ["fired"]
    client.portal.call(svc.alerts.tick, T0 + timedelta(hours=1, minutes=11))  # repeat: 1h
    cold = [e.kind for e in events if e.rule.id == "greenhouse-too-cold"]
    assert cold == ["fired", "reminder"]


def test_offline_and_stale_and_battery(client: TestClient) -> None:
    svc, events = _setup(client)
    feed(client, f"{T}/greenhouse_plug/availability", {"state": "offline"})
    feed(client, f"{T}/greenhouse_plug/availability", {"state": "online"})
    assert [(e.rule.id, e.kind) for e in events] == [("offline", "fired"), ("offline", "resolved")]
    events.clear()
    client.portal.call(svc.transports.handle, f"{T}/outdoor_th", b'{"battery": 15}', T0)
    assert [(e.rule.id, e.kind) for e in events] == [("battery-low", "fired")]
    client.portal.call(svc.alerts.tick, T0 + timedelta(hours=3))
    assert ("stale", "fired") in [(e.rule.id, e.kind) for e in events]
    client.portal.call(
        svc.transports.handle,
        f"{T}/outdoor_th",
        b'{"battery": 22}',
        T0 + timedelta(hours=3, minutes=1),
    )
    kinds = [(e.rule.id, e.kind) for e in events]
    assert ("stale", "resolved") in kinds
    assert ("battery-low", "resolved") not in kinds  # 22 < 20 + 5 hysteresis


OUTDOOR = "zigbee:0xa4c1380000000002"  # outdoor_th
H = {"X-Requested-With": "sensable"}


def _devices(**over: dict[str, Any]) -> SiteConfig:
    devices: dict[str, dict[str, Any]] = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor"},
        "greenhouse_plug": {"location": "greenhouse"},
    }
    for name, fields in over.items():
        devices[name] = {**devices[name], **fields}
    return site_config(devices=devices)


@contextmanager
def _stack(settings: Settings, cfg: SiteConfig) -> Iterator[TestClient]:
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        yield c


def _handle(c: TestClient, topic: str, payload: bytes, at: datetime) -> None:
    svc = c.app.state.svc  # type: ignore[attr-defined]
    c.portal.call(svc.transports.handle, f"{T}/{topic}", payload, at)


def _stored(c: TestClient, dev: str) -> list[tuple[str, str]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]
    rows = c.portal.call(svc.storage.list_alert_events, 100, None, dev)
    return sorted((r["rule_id"], r["kind"]) for r in rows)


def test_a_hidden_battery_device_raises_no_battery_low(settings: Settings) -> None:
    with _stack(settings, _devices(outdoor_th={"hidden": True})) as c:
        svc, events = _setup(c)
        c.portal.call(svc.transports.handle, f"{T}/outdoor_th", b'{"battery": 15}', T0)
        assert events == []
        assert svc.alerts.active() == []


def test_a_battery_device_hidden_in_the_database_raises_no_battery_low(
    settings: Settings,
) -> None:
    with _stack(settings, _devices()) as c:
        svc, events = _setup(c)
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        r = c.patch(f"/api/v1/devices/{OUTDOOR}/settings", json={"hidden": True}, headers=H)
        assert r.status_code == 200, r.text
        _handle(c, "outdoor_th", b'{"battery": 15}', T0)
        assert events == []
        assert svc.alerts.active() == []


def test_a_restart_returns_a_config_hidden_devices_alerts_to_ok(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _stack(settings, _devices()) as c:
        svc, _ = _setup(c)
        _handle(c, "outdoor_th", b'{"battery": 15}', T0)
        _handle(c, "outdoor_th/availability", b'{"state": "offline"}', T0)
        c.portal.call(svc.alerts.tick, T0 + timedelta(hours=3))
        _handle(c, "greenhouse_th", b'{"temperature": 3}', T0 + timedelta(hours=3, minutes=1))
        states = {k: st.state for k, st in svc.alerts.states.items()}
        for rule in ["battery-low", "offline", "stale"]:
            assert states[f"{rule}|{OUTDOOR}"] == "firing", rule
        assert states[f"greenhouse-too-cold|{GH}"] == "pending"
        assert f"stale|{GH}" not in states

    notified: list[Any] = []

    async def record(self: Notifier, ev: Any) -> None:
        notified.append(ev)

    monkeypatch.setattr(Notifier, "on_alert", record)
    hidden = _devices(outdoor_th={"hidden": True}, greenhouse_th={"hidden": True})
    with _stack(settings, hidden) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert svc.alerts.active() == []
        resolved = [("battery-low", "resolved"), ("offline", "resolved"), ("stale", "resolved")]
        fired = [("battery-low", "fired"), ("offline", "fired"), ("stale", "fired")]
        assert _stored(c, OUTDOOR) == sorted([*fired, *resolved])
        assert _stored(c, GH) == []
        assert sorted((e.rule.id, e.kind) for e in notified) == resolved
        later: list[Any] = []

        async def capture(ev: Any) -> None:
            later.append(ev)

        svc.alerts.listeners = [capture]
        c.portal.call(svc.alerts.tick, datetime.now(UTC) + timedelta(hours=2))
        assert [e for e in later if e.device.id in (OUTDOOR, GH)] == []


def test_a_restart_returns_a_database_hidden_devices_alert_to_ok(settings: Settings) -> None:
    with _stack(settings, _devices()) as c:
        svc, _ = _setup(c)
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        r = c.patch(f"/api/v1/devices/{OUTDOOR}/settings", json={"hidden": True}, headers=H)
        assert r.status_code == 200, r.text
        row = {
            "key": f"battery-low|{OUTDOOR}",
            "rule_id": "battery-low",
            "device_id": OUTDOOR,
            "state": "firing",
            "since": T0,
            "value": 15.0,
            "last_notified_at": T0,
        }
        c.portal.call(svc.storage.save_alert_state, row)
    with _stack(settings, _devices()) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert svc.alerts.active() == []
        assert _stored(c, OUTDOOR) == [("battery-low", "resolved")]


def test_a_restart_returns_a_rule_alert_to_ok_when_the_rule_no_longer_matches(
    settings: Settings,
) -> None:
    with _stack(settings, _devices()) as c:
        svc, _ = _setup(c)
        _handle(c, "greenhouse_th", b'{"temperature": 3}', T0)
        c.portal.call(svc.alerts.tick, T0 + timedelta(minutes=11))
        assert svc.alerts.states[f"greenhouse-too-cold|{GH}"].state == "firing"
    with _stack(settings, _devices(greenhouse_th={"location": "porch"})) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert svc.alerts.active() == []
        assert svc.alerts.states[f"greenhouse-too-cold|{GH}"].state == "ok"


def _defaults(**defaults: Any) -> SiteConfig:
    cfg = _devices()
    d = cfg.alerts.defaults.model_copy(update=defaults)
    return cfg.model_copy(update={"alerts": cfg.alerts.model_copy(update={"defaults": d})})


@pytest.mark.parametrize("stale_off", [None, timedelta(0)])
def test_a_restart_returns_to_ok_the_alerts_of_a_built_in_rule_turned_off(
    settings: Settings, stale_off: timedelta | None
) -> None:
    with _stack(settings, _devices()) as c:
        svc, _ = _setup(c)
        _handle(c, "outdoor_th", b'{"battery": 15}', T0)
        _handle(c, "outdoor_th/availability", b'{"state": "offline"}', T0)
        c.portal.call(svc.alerts.tick, T0 + timedelta(hours=3))
        for rule in ["battery-low", "offline", "stale"]:
            assert svc.alerts.states[f"{rule}|{OUTDOOR}"].state == "firing", rule
    with _stack(settings, _defaults(offline=False, battery_low=None)) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert [(a["rule_id"], a["device_id"]) for a in svc.alerts.active()] == [("stale", OUTDOOR)]
        resolved = [("battery-low", "resolved"), ("offline", "resolved")]
        assert [e for e in _stored(c, OUTDOOR) if e[1] == "resolved"] == resolved
    with _stack(settings, _defaults(stale_after=stale_off)) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        # offline is on again and the device is still offline (alerts-per-device.md, Behavior 7)
        assert [(a["rule_id"], a["device_id"]) for a in svc.alerts.active()] == [
            ("offline", OUTDOOR)
        ]


def test_a_restart_keeps_the_battery_alert_of_a_device_zigbee2mqtt_does_not_list(
    settings: Settings,
) -> None:
    with _stack(settings, _devices()) as c:
        svc, _ = _setup(c)
        _handle(c, "mystery", b'{"battery": 10}', T0)
        assert [a["rule_id"] for a in svc.alerts.active()] == ["battery-low"]
    with _stack(settings, _devices()) as c:
        svc = c.app.state.svc  # type: ignore[attr-defined]
        assert [a["rule_id"] for a in svc.alerts.active()] == ["battery-low"]


def test_the_reserved_rule_ids_are_the_built_in_rules(client: TestClient) -> None:
    svc, _ = _setup(client)
    assert set(svc.alerts.builtin) == set(BUILTIN_RULE_IDS)


def test_state_survives_restart(client: TestClient) -> None:
    svc, events = _setup(client)
    _temp(client, svc, 2.0, T0)
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=10))
    assert len(events) == 1
    from sensable.alerts import AlertEngine

    fresh = AlertEngine(
        svc.cfg,
        svc.registry,
        svc.storage,
        svc.bus,
        svc.layout,
        svc.device_settings,
        svc.alerts.conf,
    )
    client.portal.call(fresh.load)
    fresh.listeners = [events.append]  # type: ignore[list-item]
    assert fresh.active()[0]["state"] == "firing"
    client.portal.call(
        fresh.on_values, svc.registry.get(GH), {"temperature": 1.0}, T0 + timedelta(minutes=20)
    )
    assert len(events) == 1  # no re-fire


# ---------------------------------------------------------------- unplaced devices
# docs/specs/alerts-unplaced-devices.md

PLUG = "zigbee:0x282c020000000003"  # greenhouse_plug
ANYWHERE = {
    "rules": [
        {"name": "Hot anywhere", "property": "temperature", "above": 30},
        {"name": "Cold anywhere", "property": "temperature", "below": 4, "for": "10m"},
    ]
}


def _anywhere(placed: bool) -> SiteConfig:
    """The three devices placed as the file places them, or with no location at all."""
    if placed:
        return site_config(alerts=ANYWHERE)
    return site_config(
        devices={"greenhouse_th": {"label": "Greenhouse sensor"}, "outdoor_th": {}},
        alerts=ANYWHERE,
    )


def _locations_in_sensable(c: TestClient) -> None:
    assert c.post("/api/v1/locations/import", headers=H).status_code == 200


def _place(c: TestClient, dev: str, loc: str | None) -> None:
    r = c.put(f"/api/v1/devices/{dev}/location", json={"location": loc}, headers=H)
    assert r.status_code == 200, r.text


def test_with_locations_in_sensable_an_unplaced_device_raises_nothing(settings: Settings) -> None:
    with _stack(settings, _anywhere(placed=False)) as c:
        svc, events = _setup(c)
        _locations_in_sensable(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        _handle(c, "greenhouse_th", b'{"temperature": 35}', T0)
        _handle(c, "outdoor_th", b'{"temperature": 2, "battery": 15}', T0)
        c.portal.call(svc.alerts.tick, T0 + timedelta(hours=3))
        assert events == []
        assert svc.alerts.active() == []
        assert svc.alerts.rules_for(svc.registry.get(GH)) == []


def test_taking_a_location_away_ends_the_devices_alerts(settings: Settings) -> None:
    with _stack(settings, _anywhere(placed=True)) as c:
        svc, events = _setup(c)
        _locations_in_sensable(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        _handle(c, "greenhouse_th", b'{"temperature": 35}', T0)
        _handle(c, "outdoor_th", b'{"temperature": 2}', T0)  # pending: held for 10m
        assert sorted((a["rule_id"], a["state"]) for a in svc.alerts.active()) == [
            ("cold-anywhere", "pending"),
            ("hot-anywhere", "firing"),
            ("offline", "firing"),
        ]
        events.clear()
        for dev in (PLUG, GH, OUTDOOR):
            _place(c, dev, None)
        assert events == []  # a `resolved` would read as the device recovering
        assert svc.alerts.active() == []


def test_moving_locations_into_sensable_ends_the_alerts_of_devices_it_leaves_unplaced(
    settings: Settings,
) -> None:
    with _stack(settings, _anywhere(placed=False)) as c:
        svc, events = _setup(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        assert [(e.rule.id, e.kind) for e in events] == [("offline", "fired")]
        _locations_in_sensable(c)
        assert [(e.rule.id, e.kind) for e in events] == [("offline", "fired")]
        assert svc.alerts.active() == []


def test_a_device_zigbee2mqtt_does_not_list_still_alerts(settings: Settings) -> None:
    with _stack(settings, _anywhere(placed=False)) as c:
        svc, events = _setup(c)
        _locations_in_sensable(c)
        feed(
            c,
            f"{T}/bridge/devices",
            [d for d in bridge_devices() if zigbee_id(d["ieee_address"]) != PLUG],
        )
        assert not svc.registry.by_id[PLUG].in_catalog
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        assert [(e.rule.id, e.kind) for e in events] == [("offline", "fired")]


def test_placing_a_device_starts_its_alerts(settings: Settings) -> None:
    with _stack(settings, _anywhere(placed=False)) as c:
        _, events = _setup(c)
        _locations_in_sensable(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        assert events == []
        _place(c, PLUG, "greenhouse")
        assert [(e.rule.id, e.kind) for e in events] == [("offline", "fired")]
        _place(c, GH, "greenhouse")
        _handle(c, "greenhouse_th", b'{"temperature": 35}', T0)
        assert [(e.rule.id, e.kind) for e in events][1:] == [("hot-anywhere", "fired")]


def test_with_locations_in_the_file_an_unplaced_device_still_alerts(settings: Settings) -> None:
    with _stack(settings, _anywhere(placed=False)) as c:
        _, events = _setup(c)
        feed(c, f"{T}/greenhouse_plug/availability", {"state": "offline"})
        _handle(c, "greenhouse_th", b'{"temperature": 35}', T0)
        assert sorted((e.rule.id, e.kind) for e in events) == [
            ("hot-anywhere", "fired"),
            ("offline", "fired"),
        ]
