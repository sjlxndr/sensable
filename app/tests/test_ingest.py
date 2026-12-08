# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings

from .conftest import HeaderVerifier, bridge_devices, feed, site_config

T = "zigbee2mqtt"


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
