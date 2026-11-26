# SPDX-License-Identifier: Apache-2.0
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from .conftest import bridge_devices, feed

T = "zigbee2mqtt"


def test_state_before_catalog_is_merged(client: TestClient) -> None:
    # A state message arrives before bridge/devices: kept under a placeholder id...
    feed(client, f"{T}/greenhouse_th", {"temperature": 21.5, "humidity": 50, "linkquality": 120})
    r = client.get("/api/v1/devices/greenhouse_th").json()
    assert r["id"].startswith("unknown-") and not r["in_catalog"]
    # ...then merged into the IEEE-keyed device once the catalog arrives.
    feed(client, f"{T}/bridge/devices", bridge_devices())
    r = client.get("/api/v1/devices/greenhouse_th").json()
    assert r["id"] == "0xa4c1380000000001" and r["in_catalog"]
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
            svc.ingest.handle,
            f"{T}/outdoor_th",
            f'{{"temperature": {v}}}'.encode(),
            base + timedelta(minutes=10 * i),
        )
    client.portal.call(
        svc.ingest.handle,
        f"{T}/outdoor_th",
        b'{"temperature": 20}',
        base + timedelta(hours=1, minutes=5),
    )
    client.portal.call(svc.storage.rollup, base + timedelta(hours=1, minutes=30))
    pts = client.portal.call(
        svc.storage.readings_hourly,
        "0xa4c1380000000002",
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
