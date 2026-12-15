# SPDX-License-Identifier: Apache-2.0
"""The running designation type: what it applies to, what it refuses, and its periods
(docs/specs/designation-kinds.md, Behaviors 2 and 3 and acceptance criterion 2)."""

from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.config import Settings
from sensable.properties import PropertySpec
from sensable.registry import Device
from tests.conftest import HeaderVerifier, site_config
from tests.transports import ID, TRANSPORTS, devices, report

from .. import TYPE, Running, RunningIn, check, check_config
from .conftest import needs_chart

CHART_INSTALLED = not needs_chart.args[0]

NEEDS = "designation: a kind needs a device that reports a number or an on/off value"
H = {"X-Requested-With": "sensable"}
PLUG_ID = ID["greenhouse_plug"]


def device(*props: PropertySpec) -> Device:
    d = Device("0x1", "d")
    d.properties = {p.property: p for p in props}
    return d


# The device shapes the web type's tests use too (criterion 2).
SWITCH = device(
    PropertySpec(
        "state", "binary", "state", access=7, value_on="ON", value_off="OFF", group="switch"
    ),
    PropertySpec("power", "numeric", "power", unit="W"),
)
BULB = device(
    PropertySpec("state", "binary", "state", access=7, value_on="ON", value_off="OFF"),
    PropertySpec("brightness", "numeric", "brightness", access=7),
)
SENSOR = device(PropertySpec("temperature", "numeric", "temperature", unit="°C"))
DERIVED_ONLY = device(
    PropertySpec("dew_point", "numeric", "dew_point", unit="°C", access=1, derived=True)
)
ENUM_ONLY = device(PropertySpec("mode", "enum", "mode", access=7, values=("a", "b")))
EMPTY = device()


def body(**over: Any) -> RunningIn:
    base: dict[str, Any] = {
        "kind": "running",
        "device_kind": "light",
        "name": "Grow light",
        "property": "state",
        "above": 0,
    }
    return RunningIn(**{**base, **over})


def test_the_type_is_kinded() -> None:
    assert TYPE.kinded


@pytest.mark.parametrize(
    ("dev", "prop"),
    [
        pytest.param(SWITCH, "power", id="switch"),
        pytest.param(BULB, "state", id="bulb"),
        pytest.param(SENSOR, "temperature", id="sensor"),
    ],
)
def test_it_applies_to_a_device_with_a_stored_numeric_or_binary_property(
    dev: Device, prop: str
) -> None:
    d = check(dev, body(property=prop, name="  Porch light ", above=0.5))
    assert d == Running(
        kind="running", device_kind="light", name="Porch light", property=prop, above=0.5
    )


@pytest.mark.parametrize(
    "dev",
    [
        pytest.param(DERIVED_ONLY, id="derived-only"),
        pytest.param(ENUM_ONLY, id="enum-only"),
        pytest.param(EMPTY, id="no-properties"),
    ],
)
def test_it_refuses_another_device(dev: Device) -> None:
    prop = next(iter(dev.properties), "state")
    with pytest.raises(ValueError) as exc:
        check(dev, body(property=prop))
    assert str(exc.value) == NEEDS


@pytest.mark.parametrize(
    ("dev", "over", "msg"),
    [
        pytest.param(
            SENSOR,
            {"property": "humidity"},
            "designation.property: 'humidity' is not a numeric or binary property of the device",
            id="not-a-property",
        ),
        pytest.param(
            device(*ENUM_ONLY.properties.values(), *SENSOR.properties.values()),
            {"property": "mode"},
            "designation.property: 'mode' is not a numeric or binary property of the device",
            id="enum",
        ),
        pytest.param(
            device(*DERIVED_ONLY.properties.values(), *SENSOR.properties.values()),
            {"property": "dew_point"},
            "designation.property: dew_point is computed by Sensable and has no readings",
            id="derived",
        ),
        pytest.param(
            BULB, {"name": ""}, "designation.name: name must not be empty", id="empty-name"
        ),
        pytest.param(
            BULB,
            {"name": "x" * 61},
            "designation.name: name must be at most 60 characters",
            id="61-character-name",
        ),
        pytest.param(
            BULB,
            {"name": "Grow\x07light"},
            "designation.name: name must not contain control characters",
            id="control-name",
        ),
    ],
)
def test_check_refuses(dev: Device, over: dict[str, Any], msg: str) -> None:
    with pytest.raises(ValueError) as exc:
        check(dev, body(**over))
    assert str(exc.value) == msg


def test_check_config_refuses_nothing() -> None:
    d = Running(kind="running", device_kind="light", name="x", property="nope", above=0)
    assert check_config(EMPTY, d) == []


# ---------------------------------------------------------------- periods
T0 = datetime(2026, 3, 2, 12, tzinfo=UTC)
NOW = T0 + timedelta(minutes=60)
CHART = {
    "kind": "chart",
    "id": "temps",
    "location": "greenhouse",
    "title": "Temperatures",
    "settings": {
        "lines": [{"device": "greenhouse_th", "property": "temperature"}],
        "shade": ["greenhouse_plug"],
    },
}


def m(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def iso(ts: datetime) -> str:
    return ts.isoformat().replace("+00:00", "Z")


@pytest.fixture
def client(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    from sensable.api.app import create_app

    monkeypatch.setattr("sensable.panels.kind.utcnow", lambda: NOW)
    app = create_app(
        settings,
        site_config(panels=[CHART] if CHART_INSTALLED else []),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        c.headers.update({"X-Test-User": "admin@example.com"})
        devices(c)
        assert c.post("/api/v1/device-settings/import", headers=H).status_code == 200
        assert c.post("/api/v1/device-kinds", json={"name": "Light"}, headers=H).status_code == 201
        yield c


@needs_chart
def test_periods_of_a_binary_property_going_1_0_1(client: TestClient) -> None:
    lamp = {
        "kind": "running",
        "device_kind": "light",
        "name": "Lamp",
        "property": "state",
        "above": 0,
    }
    r = client.patch(f"/api/v1/devices/{PLUG_ID}/settings", json={"designation": lamp}, headers=H)
    assert r.status_code == 200, r.text
    assert r.json()["designation"] == lamp
    for minute, state in ((10, "ON"), (20, "OFF"), (30, "ON")):
        report(client, PLUG_ID, {"state": state}, at=m(minute))
    r = client.get("/api/v1/panels/temps/chart", params={"from": iso(T0), "to": iso(NOW)})
    assert r.status_code == 200, r.text
    (shade,) = r.json()["shade"]
    assert shade["name"] == "Lamp"
    got = [(i["start"], i["end"], i["ongoing"]) for i in shade["intervals"]]
    assert got == [(iso(m(10)), iso(m(20)), False), (iso(m(30)), iso(NOW), True)]


def test_the_patch_refuses_a_derived_property(client: TestClient) -> None:
    th = ID["greenhouse_th"]
    d = {
        "kind": "running",
        "device_kind": "light",
        "name": "x",
        "property": "dew_point",
        "above": 0,
    }
    r = client.patch(f"/api/v1/devices/{th}/settings", json={"designation": d}, headers=H)
    assert r.status_code == 422, r.text
    assert r.json()["detail"] == (
        "designation.property: dew_point is computed by Sensable and has no readings"
    )
