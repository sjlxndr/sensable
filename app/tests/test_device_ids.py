# SPDX-License-Identifier: Apache-2.0
"""Namespaced device IDs and how references resolve (docs/specs/transports.md, Phase 1)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from sensable.alerts import AlertEvent, Rule
from sensable.api.app import create_app
from sensable.config import Settings
from sensable.push import render
from sensable.registry import Device

from .conftest import HeaderVerifier, site_config
from .kinds import PROBE
from .transports import DEVICES, TRANSPORTS, devices, listed, report, seen

TH = "0xa4c1380000000001"  # greenhouse_th
OUTDOOR = "0xa4c1380000000002"  # outdoor_th
PLUG = "0x282c020000000003"  # greenhouse_plug


def ids(c: TestClient) -> list[str]:
    return sorted(d["id"] for d in c.get("/api/v1/devices").json()["items"])


# ---------------------------------------------------------------- resolution (criterion 8)


def test_a_reference_resolves_by_namespaced_id_then_by_friendly_name(client: TestClient) -> None:
    devices(client)
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get(f"bench:{TH}").friendly_name == "greenhouse_th"
    assert reg.get("greenhouse_th").id == f"bench:{TH}"
    # A renamed device's bare IEEE address is no longer any device's name.
    assert reg.get(TH) is None


def test_a_name_two_devices_share_resolves_to_neither(client: TestClient) -> None:
    old, new = "0x00000000000000a1", "0x00000000000000a2"
    seen(client, f"bench:{old}", "pump")
    listed(client, [f"bench:{old}"])
    # Removed from the transport's list, and a new device takes its name.
    seen(client, f"bench:{new}", "pump")
    listed(client, [f"bench:{new}"])
    reg = client.app.state.svc.registry  # type: ignore[attr-defined]
    assert reg.get("pump") is None
    assert client.get("/api/v1/devices/pump").status_code == 404
    # A report still goes to the device the transport lists under the name.
    report(client, f"bench:{new}", {"temperature": 3})
    assert reg.get(f"bench:{new}").state == {"temperature": 3}
    assert reg.get(f"bench:{old}").state == {}


def test_a_config_entry_by_a_shared_name_applies_to_neither(settings: Settings) -> None:
    old, new = "0x00000000000000a1", "0x00000000000000a2"
    cfg = site_config(devices={"pump": {"label": "Pump"}})
    app = create_app(
        settings, cfg, verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        seen(c, f"bench:{old}", "pump")
        listed(c, [f"bench:{old}"])
        assert c.get(f"/api/v1/devices/bench:{old}").json()["label"] == "Pump"
        seen(c, f"bench:{new}", "pump")
        listed(c, [f"bench:{new}"])
        assert c.get(f"/api/v1/devices/bench:{old}").json()["label"] == "pump"
        assert c.get(f"/api/v1/devices/bench:{new}").json()["label"] == "pump"


def test_unresolved_and_ambiguous_references_are_logged_at_startup(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    first = create_app(
        settings, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(first, base_url="https://sensable.test") as c:
        devices(c)
        for pump in ("0x00000000000000a1", "0x00000000000000a2"):
            seen(c, f"bench:{pump}", "pump")
            listed(c, [*(d["id"] for d in DEVICES), f"bench:{pump}"])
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
                        {"device": f"bench:{TH}", "property": "temperature"},
                        {"device": "nosuch", "property": "temperature"},
                    ],
                    "shade": ["pump"],
                },
            }
        ],
        devices={
            "greenhouse_th": {"location": "greenhouse"},  # by name
            f"bench:{OUTDOOR}": {"location": "porch"},  # by namespaced ID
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
    app = create_app(
        settings,
        cfg,
        verifier=HeaderVerifier(),
        background=False,
        kinds=[PROBE],
        transports=TRANSPORTS,
    )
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
        device=Device(f"bench:{TH}", "greenhouse_th"),
        ts=datetime(2026, 12, 8, tzinfo=UTC),
        value=None,
        unit=None,
        label="Greenhouse sensor",
        location=None,
        location_id=None,
        location_path=frozenset(),
        severity="warning",
    )
    assert render(ev, "celsius")["url"] == f"/devices/bench%3A{TH}"
