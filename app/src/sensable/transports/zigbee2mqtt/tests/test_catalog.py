# SPDX-License-Identifier: Apache-2.0
import logging
from typing import Any

import pytest

from sensable.transports.zigbee2mqtt.catalog import parse_bridge_devices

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
                "ieee_address": "0x0000000000000001",
                "friendly_name": "mystery",
                "type": "EndDevice",
                "supported": False,
                "definition": None,
            }
        ]
    )
    assert devs[0].properties.keys() == {"linkquality"}


def entry(ieee: Any, name: Any) -> dict[str, Any]:
    return {"ieee_address": ieee, "friendly_name": name, "type": "EndDevice", "definition": None}


@pytest.mark.parametrize(
    ("ieee", "name"),
    [
        ("0x1", "short"),
        ("0xA4C1380000000001", "upper_case"),
        ("0xa4c13800000000011", "long"),
        ("a4c1380000000001ab", "no_prefix"),
        ("0xa4c138000000000g", "not_hex"),
        (12345, "not_a_string"),
        ("0xa4c1380000000009", 7),
        ("0xa4c1380000000009", ""),
        ("0xa4c1380000000009", "x" * 256),
    ],
)
def test_an_entry_with_a_malformed_address_or_name_is_refused_and_logged(
    ieee: Any, name: Any, caplog: pytest.LogCaptureFixture
) -> None:
    """Issue #209: the rest of the list is still read."""
    good = entry("0xa4c1380000000005", "good")
    with caplog.at_level(logging.WARNING, logger="sensable.transports.zigbee2mqtt.catalog"):
        devs = parse_bridge_devices([entry(ieee, name), good])
    assert [d.id for d in devs] == ["zigbee:0xa4c1380000000005"]
    assert "bridge/devices" in caplog.text


def test_a_name_of_255_characters_is_read() -> None:
    assert len(parse_bridge_devices([entry("0xa4c1380000000005", "x" * 255)])) == 1
