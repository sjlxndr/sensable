# SPDX-License-Identifier: Apache-2.0
"""A powered appliance needs a device that supplies power (docs/specs/designation-applies.md,
Behavior 4 and acceptance criteria 3 and 4)."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.config import Settings
from sensable.properties import PropertySpec
from sensable.registry import Device
from tests.conftest import HeaderVerifier, bridge_devices, feed, site_config

from .. import PoweredAppliance, PoweredApplianceIn, check, check_config

REFUSAL = "a powered appliance needs a device that supplies power (a switch)"
H = {"X-Requested-With": "sensable"}
PLUG_ID = "zigbee:0x282c020000000003"
TH_ID = "zigbee:0xa4c1380000000001"


def device(*props: PropertySpec) -> Device:
    d = Device("0x1", "d")
    d.properties = {p.property: p for p in props}
    return d


# The two device shapes the web type's tests use too (criterion 4).
SWITCH = device(
    PropertySpec(
        "state", "binary", "state", access=7, value_on="ON", value_off="OFF", group="switch"
    ),
    PropertySpec("power", "numeric", "power", unit="W"),
)
SENSOR = device(PropertySpec("temperature", "numeric", "temperature", unit="°C"))


def test_check_takes_a_device_with_a_switch() -> None:
    d = check(
        SWITCH,
        PoweredApplianceIn(kind="powered_appliance", name="Heater", property="power", above=50),
    )
    assert (d.name, d.property) == ("Heater", "power")


def test_check_refuses_a_device_without_one() -> None:
    body = PoweredApplianceIn(
        kind="powered_appliance", name="Heater", property="temperature", above=5
    )
    with pytest.raises(
        ValueError, match=f"^designation: {REFUSAL.replace('(', r'\(').replace(')', r'\)')}$"
    ):
        check(SENSOR, body)


def test_check_config_refuses_a_device_without_a_switch() -> None:
    d = PoweredAppliance(kind="powered_appliance", name="Heater", property="temperature", above=5)
    assert check_config(SENSOR, d) == [f"kind: {REFUSAL}"]
    assert check_config(SWITCH, d.model_copy(update={"property": "power"})) == []


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    from sensable.api.app import create_app

    app = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        yield c


def patch(c: TestClient, dev: str, designation: dict[str, Any]) -> Any:
    return c.patch(f"/api/v1/devices/{dev}/settings", json={"designation": designation}, headers=H)


def test_the_patch_refuses_a_sensor_and_stores_a_plug(client: TestClient) -> None:
    heater = {"kind": "powered_appliance", "name": "Heater", "property": "power", "above": 50}
    r = patch(client, TH_ID, {**heater, "property": "temperature"})
    assert r.status_code == 422 and r.json()["detail"] == f"designation: {REFUSAL}"
    r = patch(client, PLUG_ID, heater)
    assert r.status_code == 200, r.text
    assert r.json()["designation"] == heater


def test_the_switch_refuses_a_config_designation_on_a_sensor(settings: Settings) -> None:
    from sensable.api.app import create_app

    mister = {"kind": "powered_appliance", "name": "Mister", "property": "humidity", "above": 90}
    cfg = site_config(devices={"greenhouse_th": {"designation": mister}})
    app = create_app(settings, cfg, verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        assert c.get(f"/api/v1/devices/{TH_ID}").json()["designation"]["name"] == "Mister"
        b = c.get("/api/v1/device-settings/import").json()
        assert b["invalid"] == [f"devices.greenhouse_th.designation.kind: {REFUSAL}"]


def test_a_stored_designation_on_a_sensor_still_loads(settings: Settings) -> None:
    from sensable.api.app import create_app

    mister = {"kind": "powered_appliance", "name": "Mister", "property": "humidity", "above": 90}
    app = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        row = {
            "device_id": TH_ID,
            "hidden": False,
            "stale_after_seconds": None,
            "designation": mister,
            "card_properties": None,
            "label": None,
        }
        c.portal.call(c.app.state.svc.storage.save_device_settings, [row])  # type: ignore[attr-defined]
    again = create_app(settings, site_config(), verifier=HeaderVerifier(), background=False)
    with TestClient(again, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        feed(c, "zigbee2mqtt/bridge/devices", bridge_devices())
        assert c.get(f"/api/v1/devices/{TH_ID}").json()["designation"] == mister
