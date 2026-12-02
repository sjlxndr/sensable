# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient

from zbui.api.app import create_app
from zbui.config import Settings

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

T = "zigbee2mqtt"
T0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
GH = "0xa4c1380000000001"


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
        svc.ingest.handle,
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
    client.portal.call(svc.ingest.handle, f"{T}/outdoor_th", b'{"battery": 15}', T0)
    assert [(e.rule.id, e.kind) for e in events] == [("battery-low", "fired")]
    client.portal.call(svc.alerts.tick, T0 + timedelta(hours=3))
    assert ("stale", "fired") in [(e.rule.id, e.kind) for e in events]
    client.portal.call(
        svc.ingest.handle, f"{T}/outdoor_th", b'{"battery": 22}', T0 + timedelta(hours=3, minutes=1)
    )
    kinds = [(e.rule.id, e.kind) for e in events]
    assert ("stale", "resolved") in kinds
    assert ("battery-low", "resolved") not in kinds  # 22 < 20 + 5 hysteresis


def test_a_hidden_battery_device_raises_no_battery_low(settings: Settings) -> None:
    devices = {
        "greenhouse_th": {"location": "greenhouse", "label": "Greenhouse sensor"},
        "outdoor_th": {"location": "porch", "label": "Outdoor", "hidden": True},
        "greenhouse_plug": {"location": "greenhouse"},
    }
    cfg = site_config(devices=devices)
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://zbui.test") as c:
        svc, events = _setup(c)
        c.portal.call(svc.ingest.handle, f"{T}/outdoor_th", b'{"battery": 15}', T0)
        assert events == []
        assert svc.alerts.active() == []


def test_state_survives_restart(client: TestClient) -> None:
    svc, events = _setup(client)
    _temp(client, svc, 2.0, T0)
    client.portal.call(svc.alerts.tick, T0 + timedelta(minutes=10))
    assert len(events) == 1
    from zbui.alerts import AlertEngine

    fresh = AlertEngine(
        svc.cfg, svc.registry, svc.storage, svc.bus, svc.layout, svc.device_settings
    )
    client.portal.call(fresh.load)
    fresh.listeners = [events.append]  # type: ignore[list-item]
    assert fresh.active()[0]["state"] == "firing"
    client.portal.call(
        fresh.on_values, svc.registry.get(GH), {"temperature": 1.0}, T0 + timedelta(minutes=20)
    )
    assert len(events) == 1  # no re-fire
