# SPDX-License-Identifier: Apache-2.0
import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

T = "zigbee2mqtt"


def test_state_before_catalog_is_merged(client: TestClient) -> None:
    # A state message arrives before bridge/devices: kept under a placeholder id...
    feed(client, f"{T}/greenhouse_th", {"temperature": 21.5, "humidity": 50, "linkquality": 120})
    r = client.get("/api/v1/devices/greenhouse_th").json()
    assert r["id"].startswith("zigbee:unknown-") and not r["in_catalog"]
    # ...then merged into the listed device once the catalog arrives.
    feed(client, f"{T}/bridge/devices", bridge_devices())
    r = client.get("/api/v1/devices/greenhouse_th").json()
    assert r["id"] == "zigbee:0xa4c1380000000001" and r["in_catalog"]
    assert r["state"]["temperature"] == 21.5
    series = client.get(f"/api/v1/devices/{r['id']}/properties/temperature/readings").json()
    assert [p["value"] for p in series["items"]] == [21.5]


def test_state_and_availability(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    feed(
        client,
        f"{T}/greenhouse_plug",
        {
            "state": "ON",
            "power": 12.3,
            "voltage": 121.4,
            "power_on_behavior": "previous",
            "linkquality": 180,
        },
    )
    feed(client, f"{T}/greenhouse_plug/availability", {"state": "online"})
    d = client.get("/api/v1/devices/greenhouse_plug").json()
    assert d["availability"] == "online"
    assert d["state"]["state"] == "ON"
    s = client.get(f"/api/v1/devices/{d['id']}/properties/state/readings").json()
    assert s["items"][0]["value"] == 1.0
    # enum values are kept raw, not stored as a time series
    e = client.get(f"/api/v1/devices/{d['id']}/properties/power_on_behavior/readings").json()
    assert e["items"] == []


def test_ignores_set_and_bridge_noise(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    feed(client, f"{T}/greenhouse_plug/set", {"state": "OFF"})
    feed(client, f"{T}/bridge/logging", {"level": "info", "message": "x"})
    feed(client, f"{T}/greenhouse_th", b"not json")
    assert client.get("/api/v1/devices/greenhouse_plug").json()["state"] == {}


def test_friendly_name_with_slash(client: TestClient) -> None:
    feed(client, f"{T}/garden/bed1/soil", {"soil_moisture": 33})
    feed(client, f"{T}/garden/bed1/soil/availability", {"state": "offline"})
    (d,) = client.get("/api/v1/devices").json()["items"]
    assert d["friendly_name"] == "garden/bed1/soil"
    d = client.get(f"/api/v1/devices/{d['id']}").json()
    assert d["state"]["soil_moisture"] == 33 and d["availability"] == "offline"


def test_hourly_rollup(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    svc = client.app.state.svc  # type: ignore[attr-defined]
    base = datetime(2026, 1, 1, 10, tzinfo=UTC)
    for i, v in enumerate([10.0, 12.0, 14.0]):
        client.portal.call(
            svc.transports.handle,
            f"{T}/outdoor_th",
            f'{{"temperature": {v}}}'.encode(),
            base + timedelta(minutes=10 * i),
        )
    client.portal.call(
        svc.transports.handle,
        f"{T}/outdoor_th",
        b'{"temperature": 20}',
        base + timedelta(hours=1, minutes=5),
    )
    client.portal.call(svc.storage.rollup, base + timedelta(hours=1, minutes=30))
    pts = client.portal.call(
        svc.storage.readings_hourly,
        "zigbee:0xa4c1380000000002",
        "temperature",
        base,
        base + timedelta(hours=2),
    )
    assert [(p.min, p.max, p.value, p.count) for p in pts] == [
        (10.0, 14.0, 12.0, 3),  # from the rollup table
        (20.0, 20.0, 20.0, 1),  # current hour, computed live
    ]


def test_device_removed_from_catalog_is_hidden(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    assert len(client.get("/api/v1/devices").json()["items"]) == 3
    remaining = [d for d in bridge_devices() if d["friendly_name"] != "outdoor_th"]
    feed(client, f"{T}/bridge/devices", remaining)
    names = {d["friendly_name"] for d in client.get("/api/v1/devices").json()["items"]}
    assert names == {"greenhouse_th", "greenhouse_plug"}


# ---------------------------------------------------------------- republished state
# docs/specs/republished-state.md
TH = "zigbee:0xa4c1380000000001"  # greenhouse_th
R0 = datetime(2026, 1, 1, 6, tzinfo=UTC)
SEEN = "2026-01-01T06:00:00.000Z"
REPORT: dict[str, Any] = {
    "temperature": 20.5,
    "linkquality": 120,
    "count": 1,
    "color": {"x": 0.1, "y": 0.2},
    "effects": ["a", "b"],
    # PostgreSQL's JSONB returns object keys shortest first, so these come back reordered.
    "options": {"transition": 2, "x": 1},
    "action": "single",
    "last_seen": SEEN,
}
# What Zigbee2MQTT republishes for REPORT: its cache, which leaves out `action`.
REPUBLISH = {k: v for k, v in REPORT.items() if k != "action"}


def _handle(client: TestClient, payload: dict[str, Any], at: datetime) -> None:
    svc = client.app.state.svc  # type: ignore[attr-defined]
    raw = json.dumps(payload).encode()
    client.portal.call(svc.transports.handle, f"{T}/greenhouse_th", raw, at)  # type: ignore[union-attr]


def _messages(client: TestClient) -> list[dict[str, Any]]:
    svc = client.app.state.svc  # type: ignore[attr-defined]
    return client.portal.call(svc.storage.list_messages, TH, 100, None)  # type: ignore[union-attr,no-any-return]


def _count(kind: str) -> float:
    return (
        REGISTRY.get_sample_value(
            "sensable_mqtt_messages_total", {"transport": "zigbee2mqtt", "kind": kind}
        )
        or 0.0
    )


def _stale_fired(client: TestClient) -> list[Any]:
    svc = client.app.state.svc  # type: ignore[attr-defined]
    events: list[Any] = []

    async def capture(ev: Any) -> None:
        events.append(ev)

    svc.alerts.listeners = [capture]
    _handle(client, REPORT, R0)
    client.portal.call(svc.alerts.tick, R0 + timedelta(hours=3))  # type: ignore[union-attr]
    assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired")]
    return events


def test_republish_changes_nothing(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    events = _stale_fired(client)
    svc = client.app.state.svc  # type: ignore[attr-defined]
    dev = svc.registry.get(TH)
    state, stored = dict(dev.state), _messages(client)
    published: list[str] = []
    svc.bus.publish = lambda event, data: published.append(event)
    republished, reports = _count("republished"), _count("state")

    _handle(client, REPUBLISH, R0 + timedelta(hours=4))

    assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired")]
    assert _messages(client) == stored
    assert dev.state == state and dev.last_seen == R0
    assert published == []
    assert (_count("republished"), _count("state")) == (republished + 1, reports)


def test_report_with_a_newer_last_seen_resolves_stale(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    events = _stale_fired(client)
    at = R0 + timedelta(hours=4)
    _handle(client, {**REPUBLISH, "last_seen": "2026-01-01T10:00:00.000Z"}, at)
    assert [(e.rule.id, e.kind) for e in events] == [("stale", "fired"), ("stale", "resolved")]
    assert client.app.state.svc.registry.get(TH).last_seen == at  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "change",
    [
        pytest.param({"temperature": 20.6}, id="value"),
        pytest.param({"color": {"x": 0.1, "y": 0.3}}, id="nested-object"),
        pytest.param({"effects": ["a"]}, id="list"),
        pytest.param({"contact": None}, id="new-key-null"),
        pytest.param({"count": True}, id="true-for-1"),
        pytest.param({"count": 1.0}, id="float-for-int"),
        pytest.param({"last_seen": "2026-01-01T06:00:00.001Z"}, id="last-seen-other"),
    ],
)
def test_anything_new_is_a_report(client: TestClient, change: dict[str, Any]) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    _handle(client, REPORT, R0)
    before = len(_messages(client))
    _handle(client, {**REPUBLISH, **change}, R0 + timedelta(hours=1))
    assert len(_messages(client)) == before + 1


def test_first_message_is_a_report(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    _handle(client, REPUBLISH, R0)
    assert len(_messages(client)) == 1
    assert client.app.state.svc.registry.get(TH).last_seen == R0  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "last_seen",
    [pytest.param({}, id="absent"), pytest.param({"last_seen": 1767247200000}, id="number")],
)
def test_without_a_string_last_seen_is_a_report(
    client: TestClient, last_seen: dict[str, Any]
) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    plain = {**{k: v for k, v in REPORT.items() if k != "last_seen"}, **last_seen}
    _handle(client, plain, R0)
    _handle(client, plain, R0 + timedelta(hours=1))
    assert len(_messages(client)) == 2


def test_republish_after_restart(settings: Settings) -> None:
    def app() -> TestClient:
        return TestClient(
            create_app(settings, site_config(), verifier=HeaderVerifier(), background=False),
            base_url="https://sensable.test",
        )

    with app() as c:
        feed(c, f"{T}/bridge/devices", bridge_devices())
        _handle(c, REPORT, R0)
    with app() as c:
        before = len(_messages(c))
        _handle(c, REPUBLISH, R0 + timedelta(hours=1))
        assert len(_messages(c)) == before
        assert c.app.state.svc.registry.get(TH).last_seen == R0  # type: ignore[attr-defined]


# ---------------------------------------------------------------- derived humidity
# docs/specs/derived-humidity.md
GH_TH = "zigbee:0xa4c1380000000001"


def _events(client: TestClient) -> list[dict[str, Any]]:
    bus = client.app.state.svc.bus  # type: ignore[attr-defined]
    seen: list[dict[str, Any]] = []
    publish = bus.publish

    def capture(event: str, data: dict[str, Any]) -> None:
        if event == "state":
            seen.append(data)
        publish(event, data)

    bus.publish = capture
    return seen


def _values(client: TestClient, prop: str) -> list[float]:
    s = client.get(f"/api/v1/devices/{GH_TH}/properties/{prop}/readings").json()
    return [p["value"] for p in s["items"]]


def _catalog_with(name: str, extra: list[dict[str, Any]], unit: str | None = None) -> Any:
    devs = bridge_devices()
    for d in devs:
        if d["friendly_name"] == name:
            exposes = d["definition"]["exposes"]
            exposes.extend(extra)
            if unit:
                next(e for e in exposes if e["property"] == "temperature")["unit"] = unit
    return devs


def test_derived_properties_in_api(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    props = client.get(f"/api/v1/devices/{GH_TH}").json()["properties"]
    keys = [p["property"] for p in props]
    i = keys.index("humidity")
    assert keys[i + 1 : i + 3] == ["dew_point", "absolute_humidity"]
    by = {p["property"]: p for p in props}
    assert by["dew_point"]["derived"] and by["absolute_humidity"]["derived"]
    assert by["dew_point"]["unit"] == "°C" and by["absolute_humidity"]["unit"] == "g/m³"
    assert not any(
        p["derived"] for p in props if p["property"] not in ("dew_point", "absolute_humidity")
    )
    plug = client.get("/api/v1/devices/greenhouse_plug").json()["properties"]
    assert not any(p["derived"] for p in plug)


def test_reported_dew_point_is_not_derived(client: TestClient) -> None:
    own = {
        "type": "numeric",
        "name": "dew_point",
        "property": "dew_point",
        "access": 1,
        "unit": "°C",
    }
    feed(client, f"{T}/bridge/devices", _catalog_with("greenhouse_th", [own]))
    by = {p["property"]: p for p in client.get(f"/api/v1/devices/{GH_TH}").json()["properties"]}
    assert not by["dew_point"]["derived"] and by["absolute_humidity"]["derived"]
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50, "dew_point": 11.5})
    assert _values(client, "dew_point") == [11.5]
    assert _values(client, "absolute_humidity") == [8.62]


def test_reported_absolute_humidity_is_not_derived(client: TestClient) -> None:
    own = {
        "type": "numeric",
        "name": "absolute_humidity",
        "property": "absolute_humidity",
        "access": 1,
        "unit": "g/m³",
    }
    feed(client, f"{T}/bridge/devices", _catalog_with("greenhouse_th", [own]))
    by = {p["property"]: p for p in client.get(f"/api/v1/devices/{GH_TH}").json()["properties"]}
    assert not by["absolute_humidity"]["derived"] and by["dew_point"]["derived"]
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50, "absolute_humidity": 9})
    assert _values(client, "absolute_humidity") == [9.0]
    assert _values(client, "dew_point") == [9.26]


def test_fahrenheit_temperature_is_not_derived(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", _catalog_with("greenhouse_th", [], unit="°F"))
    keys = [p["property"] for p in client.get(f"/api/v1/devices/{GH_TH}").json()["properties"]]
    assert "dew_point" not in keys and "absolute_humidity" not in keys
    feed(client, f"{T}/greenhouse_th", {"temperature": 68, "humidity": 50})
    assert _values(client, "dew_point") == []


def test_derived_specs_survive_restart_and_are_not_stored(settings: Settings) -> None:
    def app() -> Any:
        return create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)

    with TestClient(app(), base_url="https://sensable.test") as c:
        feed(c, f"{T}/bridge/devices", bridge_devices())
        rows = c.portal.call(c.app.state.svc.storage.list_devices)  # type: ignore[attr-defined]
    for r in rows:
        for p in (r.get("properties") or {}).values():
            assert "derived" not in p, (r["id"], p)
        assert "dew_point" not in (r.get("properties") or {})
    with TestClient(app(), base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        by = {p["property"]: p for p in c.get(f"/api/v1/devices/{GH_TH}").json()["properties"]}
        assert by["dew_point"]["derived"] and by["absolute_humidity"]["derived"]
        assert not by["temperature"]["derived"]


def test_message_stores_derived_readings(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    seen = _events(client)
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50, "battery": 90})
    assert _values(client, "dew_point") == [9.26]
    assert _values(client, "absolute_humidity") == [8.62]
    ts = {
        p: client.get(f"/api/v1/devices/{GH_TH}/properties/{p}/readings").json()["items"][0]["ts"]
        for p in ("temperature", "dew_point", "absolute_humidity")
    }
    assert len(set(ts.values())) == 1
    state = client.get(f"/api/v1/devices/{GH_TH}").json()["state"]
    assert (state["dew_point"], state["absolute_humidity"]) == (9.26, 8.62)
    assert seen[-1]["state"] == {
        "temperature": 20,
        "humidity": 50,
        "battery": 90,
        "dew_point": 9.26,
        "absolute_humidity": 8.62,
    }


@pytest.mark.parametrize(
    "payload",
    [
        {"temperature": 20, "humidity": 150},
        {"temperature": 75, "humidity": 50},
        {"temperature": 20, "humidity": 0},
        {"temperature": 20},
        {"humidity": 50},
        {"temperature": 20, "humidity": True},
    ],
)
def test_refused_message_nulls_derived_state(client: TestClient, payload: dict[str, Any]) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50})
    seen = _events(client)
    feed(client, f"{T}/greenhouse_th", {**payload, "battery": 80})
    assert _values(client, "dew_point") == [9.26]
    assert _values(client, "absolute_humidity") == [8.62]
    assert _values(client, "battery") == [80.0]
    state = client.get(f"/api/v1/devices/{GH_TH}").json()["state"]
    assert state["dew_point"] is None and state["absolute_humidity"] is None
    assert seen[-1]["state"]["dew_point"] is None
    assert seen[-1]["state"]["absolute_humidity"] is None


def test_payload_cannot_set_derived_property(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    seen = _events(client)
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50, "dew_point": 99})
    assert _values(client, "dew_point") == [9.26]
    assert client.get(f"/api/v1/devices/{GH_TH}").json()["state"]["dew_point"] == 9.26
    assert seen[-1]["state"]["dew_point"] == 9.26
    (msg,) = client.get(f"/api/v1/devices/{GH_TH}/messages").json()["items"]
    assert msg["payload"]["dew_point"] == 99


def test_raw_message_has_no_derived_keys(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    feed(client, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50})
    (msg,) = client.get(f"/api/v1/devices/{GH_TH}/messages").json()["items"]
    assert msg["payload"] == {"temperature": 20, "humidity": 50}


def test_alert_rule_on_dew_point(settings: Settings) -> None:
    rule = {
        "name": "Condensation",
        "match": {"location": "greenhouse"},
        "property": "dew_point",
        "above": 15,
    }
    cfg = site_config(alerts={"rules": [rule]})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        feed(c, f"{T}/bridge/devices", bridge_devices())
        svc = c.app.state.svc  # type: ignore[attr-defined]
        feed(c, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 50})  # dew point 9.26
        assert svc.alerts.active() == []
        feed(c, f"{T}/greenhouse_th", {"temperature": 20, "humidity": 90})  # dew point 18.3
        assert [a["rule_id"] for a in svc.alerts.active()] == ["condensation"]
