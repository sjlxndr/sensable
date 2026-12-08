# SPDX-License-Identifier: Apache-2.0
from sensable.catalog import parse_bridge_devices

from .conftest import bridge_devices


def test_parse_devices_flattens_exposes() -> None:
    devs = {d.friendly_name: d for d in parse_bridge_devices(bridge_devices())}
    assert set(devs) == {"Coordinator", "greenhouse_th", "outdoor_th", "greenhouse_plug"}
    th = devs["greenhouse_th"]
    assert th.battery_powered
    assert th.properties["temperature"].unit == "°C"
    assert th.properties["voltage"].diagnostic  # battery mV
    assert "linkquality" in th.properties  # added even though not in exposes
    plug = devs["greenhouse_plug"]
    state = plug.properties["state"]
    assert state.type == "binary" and state.writable and state.group == "switch"
    assert state.to_value("ON") == 1.0 and state.to_value("OFF") == 0.0
    assert not plug.properties["voltage"].diagnostic  # mains V is a measurement
    assert not plug.battery_powered


def test_unsupported_device_has_no_definition() -> None:
    devs = parse_bridge_devices(
        [
            {
                "ieee_address": "0x1",
                "friendly_name": "mystery",
                "type": "EndDevice",
                "supported": False,
                "definition": None,
            }
        ]
    )
    assert devs[0].properties.keys() == {"linkquality"}
