# SPDX-License-Identifier: Apache-2.0
"""Namespaced device IDs and how references resolve (docs/specs/transports.md, Phase 1)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.alerts import AlertEvent, Rule
from sensable.api.app import create_app
from sensable.config import Settings
from sensable.push import render
from sensable.registry import Device
from sensable.transports.zigbee2mqtt.catalog import placeholder_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config
from .kinds import PROBE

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


# ---------------------------------------------------------------- resolution (criterion 8)


def test_a_reference_resolves_by_namespaced_id_then_by_friendly_name(client: TestClient) -> None:
    feed(client, f"{T}/bridge/devices", bridge_devices())
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get(f"zigbee:{TH}").friendly_name == "greenhouse_th"
    assert reg.get("greenhouse_th").id == f"zigbee:{TH}"
    # A renamed device's bare IEEE address is no longer any device's name.
    assert reg.get(TH) is None


def test_a_bare_ieee_address_resolves_as_a_never_renamed_devices_name(
    client: TestClient,
) -> None:
    fresh = "0x4ce175535aad0000"
    feed(client, f"{T}/bridge/devices", [listed(fresh, fresh)])
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get(fresh).id == f"zigbee:{fresh}"


def test_a_name_two_devices_share_resolves_to_neither(client: TestClient) -> None:
    old, new = "0x00000000000000a1", "0x00000000000000a2"
    feed(client, f"{T}/bridge/devices", [listed(old, "pump")])
    # Removed from Zigbee2MQTT, and a new device takes its name.
    feed(client, f"{T}/bridge/devices", [listed(new, "pump")])
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get("pump") is None
    assert client.get("/api/v1/devices/pump").status_code == 404
    # A state message still goes to the device Zigbee2MQTT lists under the name.
    feed(client, f"{T}/pump", {"temperature": 3})
    assert reg.get(f"zigbee:{new}").state == {"temperature": 3}
    assert reg.get(f"zigbee:{old}").state == {}


def test_a_config_entry_by_a_shared_name_applies_to_neither(settings: Settings) -> None:
    old, new = "0x00000000000000a1", "0x00000000000000a2"
    cfg = site_config(devices={"pump": {"label": "Pump"}})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, f"{T}/bridge/devices", [listed(old, "pump")])
        assert c.get(f"/api/v1/devices/zigbee:{old}").json()["label"] == "Pump"
        feed(c, f"{T}/bridge/devices", [listed(new, "pump")])
        assert c.get(f"/api/v1/devices/zigbee:{old}").json()["label"] == "pump"
        assert c.get(f"/api/v1/devices/zigbee:{new}").json()["label"] == "pump"


def test_unresolved_and_ambiguous_references_are_logged_at_startup(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    first = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(first, base_url="https://sensable.test") as c:
        feed(c, f"{T}/bridge/devices", [*bridge_devices(), listed("0x00000000000000a1", "pump")])
        feed(c, f"{T}/bridge/devices", [*bridge_devices(), listed("0x00000000000000a2", "pump")])
    cfg = site_config(
        kinds=[PROBE],
        panels=[
            {
                "kind": "probe",
                "id": "temps",
                "location": "greenhouse",
                "title": "Temperatures",
                "settings": {
                    "lines": [
                        {"device": f"zigbee:{TH}", "property": "temperature"},
                        {"device": "nosuch", "property": "temperature"},
                    ],
                    "shade": ["pump"],
                },
            }
        ],
        devices={
            "greenhouse_th": {"location": "greenhouse"},  # by name
            f"zigbee:{OUTDOOR}": {"location": "porch"},  # by namespaced ID
            PLUG: {"location": "greenhouse"},  # renamed, so its bare address names nothing
            "pump": {"location": "greenhouse"},  # two devices share it
        },
        alerts={
            "rules": [
                {
                    "name": "Shed too cold",
                    "match": {"device": "nosuch"},
                    "property": "temperature",
                    "below": 4,
                }
            ]
        },
    )
    caplog.set_level(logging.WARNING, logger="sensable")
    caplog.clear()  # the first start found no devices stored yet
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False, kinds=[PROBE])
    with TestClient(app, base_url="https://sensable.test"):
        pass
    [msg] = [r.getMessage() for r in caplog.records if "resolve" in r.getMessage()]
    assert f"devices.{PLUG}" in msg
    assert "devices.pump" in msg and "ambiguous" in msg
    assert "alerts.rules.shed-too-cold.match.device" in msg
    assert "panels.temps.settings.lines.1.device" in msg
    assert "panels.temps.settings.shade.0 (ambiguous)" in msg
    assert "panels.temps.settings.lines.0.device" not in msg
    assert "greenhouse_th" not in msg and OUTDOOR not in msg


# ---------------------------------------------------------------- URLs (criterion 9)


def test_a_push_notifications_url_encodes_the_device_id() -> None:
    rule = Rule(id="offline", kind="offline", name="Offline", levels=(("warning", None),))
    ev = AlertEvent(
        kind="fired",
        rule=rule,
        device=Device(f"zigbee:{TH}", "greenhouse_th"),
        ts=datetime(2026, 12, 8, tzinfo=UTC),
        value=None,
        unit=None,
        label="Greenhouse sensor",
        location=None,
        location_id=None,
        location_path=frozenset(),
        severity="warning",
    )
    assert render(ev, "celsius")["url"] == f"/devices/zigbee%3A{TH}"
