# SPDX-License-Identifier: Apache-2.0
import time

from zbsim.sim import Environment, bridge_devices, parse_devices, step


def test_devices_and_catalog() -> None:
    devs = parse_devices("a:SNZB-02WD:outdoor,b:3RSP02028BZ")
    cat = bridge_devices(devs)
    assert cat[0]["type"] == "Coordinator"
    assert [d["friendly_name"] for d in cat[1:]] == ["a", "b"]
    assert cat[2]["type"] == "Router" and cat[2]["definition"]["model"] == "3RSP02028BZ"
    assert len({d["ieee_address"] for d in cat}) == 3


def test_sensor_payload_shape_and_reporting() -> None:
    (d,) = parse_devices("t:SNZB-02WD")
    env = Environment(seed=1)
    now = time.time()
    first = step(d, env, now, now, 5)
    assert first is not None
    assert set(first) >= {"temperature", "humidity", "battery", "voltage", "linkquality"}
    assert step(d, env, now, now + 1, 1) is None  # min interval 5 s
    d.override["temperature"] = -5
    p = step(d, env, now, now + 10, 9)
    assert p is not None and p["temperature"] < -4


def test_plug_off_reports_zero_power() -> None:
    (d,) = parse_devices("p:3RSP02028BZ")
    env = Environment(seed=2)
    now = time.time()
    assert step(d, env, now, now, 5)["state"] == "ON"  # type: ignore[index]
    d.state["state"] = "OFF"
    p = step(d, env, now, now + 10, 10)
    assert p is not None and p["power"] == 0.0 and p["state"] == "OFF"
