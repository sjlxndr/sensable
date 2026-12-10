# SPDX-License-Identifier: Apache-2.0
"""How Zigbee2MQTT's topics become devices: IDs, placeholders, names, ignored topics and
republished state (docs/specs/transports.md, docs/specs/republished-state.md)."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.transports.zigbee2mqtt.catalog import placeholder_id
from tests.conftest import HeaderVerifier, site_config

from .conftest import bridge_devices, feed

T = "zigbee2mqtt"
TH = "0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "0xa4c1380000000002"  # outdoor_th
PLUG = "0x282c020000000003"  # greenhouse_plug


def listed(ieee: str, name: str) -> dict[str, Any]:
    """A bridge/devices entry with nothing but what the catalog needs."""
    return {
        "ieee_address": ieee,
        "friendly_name": name,
        "type": "EndDevice",
        "supported": True,
        "definition": {"model": "M", "vendor": "V", "description": "d", "exposes": []},
    }


def ids(c: TestClient) -> list[str]:
    return sorted(d["id"] for d in c.get("/api/v1/devices").json()["items"])


def test_a_listed_device_gets_a_zigbee_id(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    assert ids(client) == sorted(f"zigbee:{x}" for x in (TH, OUTDOOR, PLUG))
    assert client.get(f"/api/v1/devices/zigbee:{TH}").json()["friendly_name"] == "greenhouse_th"


def test_a_device_seen_before_the_list_gets_a_namespaced_placeholder(client: TestClient) -> None:
    feed(client, f"{T}/shed", {"temperature": 7})
    assert placeholder_id("shed").startswith("zigbee:unknown-")
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get(placeholder_id("shed")) is reg.get("shed")
    assert reg.get("shed").state == {"temperature": 7}
    # Once listed, the placeholder's state moves to the device and the placeholder goes.
    feed(client, f"{T}/bridge/devices", [listed("0x00000000000000aa", "shed")])
    assert reg.get(placeholder_id("shed")) is None
    assert reg.get("zigbee:0x00000000000000aa").state == {"temperature": 7}


@pytest.mark.parametrize("listed_first", [True, False])
def test_a_name_a_removed_and_a_listed_device_share_reaches_the_listed_one_after_a_restart(
    client: TestClient, listed_first: bool
) -> None:
    """Issue #210: rows come back from storage in no set order."""
    svc = client.app.state.svc  # type: ignore[attr-defined]
    z = "zigbee2mqtt"
    rows = [
        {"id": f"zigbee:{PLUG}", "friendly_name": "shed", "in_catalog": True, "transport": z},
        {"id": f"zigbee:{TH}", "friendly_name": "shed", "in_catalog": False, "transport": z},
    ]
    svc.registry.load_rows(rows if listed_first else rows[::-1])
    assert svc.registry.by_name["shed"].id == f"zigbee:{PLUG}"
    assert svc.transports.running(z).topic_id("shed") == f"zigbee:{PLUG}"


def test_a_bare_ieee_address_resolves_as_a_never_renamed_devices_name(
    client: TestClient,
) -> None:
    fresh = "0x4ce175535aad0000"
    feed(client, f"{T}/bridge/devices", [listed(fresh, fresh)])
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get(fresh).id == f"zigbee:{fresh}"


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


# ---------------------------------------------------------------- republished state
# docs/specs/republished-state.md
TH_ID = "zigbee:0xa4c1380000000001"  # greenhouse_th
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
    return client.portal.call(svc.storage.list_messages, TH_ID, 100, None)  # type: ignore[union-attr,no-any-return]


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
    dev = svc.registry.get(TH_ID)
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
    assert client.app.state.svc.registry.get(TH_ID).last_seen == at  # type: ignore[attr-defined]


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
    assert client.app.state.svc.registry.get(TH_ID).last_seen == R0  # type: ignore[attr-defined]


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
        assert c.app.state.svc.registry.get(TH_ID).last_seen == R0  # type: ignore[attr-defined]


# ---------------------------------------------------------------- size limits and removal
# docs/specs/transports.md, criteria 17 and 36


def _dropped(reason: str) -> float:
    v = REGISTRY.get_sample_value(
        "sensable_transport_dropped_total", {"transport": "zigbee2mqtt", "reason": reason}
    )
    return v or 0.0


def _padded(size: int) -> list[dict[str, Any]]:
    entry = listed(PLUG, "big_list_plug")
    entry["definition"]["description"] = "x" * size
    return [entry]


def test_a_device_list_over_the_default_limit_is_read(client: TestClient) -> None:
    before = _dropped("size")
    feed(client, f"{T}/bridge/devices", _padded(100 * 1024))
    assert ids(client) == [f"zigbee:{PLUG}"]
    assert _dropped("size") == before


def test_a_device_list_over_its_limit_is_dropped_and_counted(client: TestClient) -> None:
    before = _dropped("size")
    feed(client, f"{T}/bridge/devices", _padded(8 * 1024 * 1024))
    assert ids(client) == []
    assert _dropped("size") == before + 1


def test_a_state_message_for_a_removed_device_does_not_list_it_again(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    feed(
        client,
        f"{T}/bridge/devices",
        [d for d in bridge_devices() if d["friendly_name"] != "greenhouse_th"],
    )
    feed(client, f"{T}/greenhouse_th", {"temperature": 20.0})
    feed(client, f"{T}/greenhouse_th/availability", {"state": "online"})
    d = client.get(f"/api/v1/devices/zigbee:{TH}").json()
    assert d["in_catalog"] is False
    assert d["state"]["temperature"] == 20.0


def test_one_device_list_past_the_cap_creates_only_up_to_it(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    conn = client.app.state.svc.transports.connection("zigbee2mqtt")  # type: ignore[attr-defined]
    monkeypatch.setattr(conn.settings, "max_devices", 2)
    before = _dropped("cap")
    addresses = [f"0x00000000000000b{i}" for i in range(4)]
    feed(client, f"{T}/bridge/devices", [listed(a, f"cap_{a[-2:]}") for a in addresses])
    assert len(ids(client)) == 2
    assert _dropped("cap") == before + 2


def test_definitions_over_the_default_limit_are_ignored_not_dropped(client: TestClient) -> None:
    before = _dropped("size")
    feed(client, f"{T}/bridge/definitions", {"clusters": "x" * (300 * 1024)})
    assert _dropped("size") == before


@pytest.mark.parametrize("state", ["error", "starting", 3])
def test_a_bridge_state_other_than_online_or_offline_reads_as_unknown(
    client: TestClient, state: Any
) -> None:
    feed(client, f"{T}/bridge/state", {"state": state})
    r = client.get("/api/v1/site")
    assert r.status_code == 200, r.text
    (z,) = [t for t in r.json()["transports"] if t["kind"] == "zigbee2mqtt"]
    assert z["upstream"] is None


@pytest.mark.parametrize(
    "info",
    [
        {"network": 3},
        {"coordinator": "x"},
        {"network": {"channel": [1]}},
        {"network": {"channel": False}},
    ],
)
def test_a_bridge_info_field_of_the_wrong_shape_reads_as_absent(
    client: TestClient, info: dict[str, Any]
) -> None:
    feed(client, f"{T}/bridge/info", {"version": "2.14.3", **info})
    r = client.get("/api/v1/site")
    assert r.status_code == 200, r.text
    (z,) = [t for t in r.json()["transports"] if t["kind"] == "zigbee2mqtt"]
    assert z["facts"] == [{"label": "Version", "value": "2.14.3"}]


@pytest.mark.parametrize(
    "bad",
    [3, "x", {**listed(OUTDOOR, "o"), "definition": "x"}, {**listed(OUTDOOR, "o"), "type": []}],
)
def test_a_malformed_device_list_entry_is_refused_and_the_others_read(
    client: TestClient, bad: Any, caplog: pytest.LogCaptureFixture
) -> None:
    feed(client, f"{T}/bridge/devices", [bad, listed(PLUG, "plug")])
    assert ids(client) == [f"zigbee:{PLUG}"]
    assert "bridge/devices entry" in caplog.text
