# SPDX-License-Identifier: Apache-2.0
"""Property overrides (docs/specs/transports.md, Property specs; criteria 14, 15, 38 and 40, and
the rest of "How an override is held and checked")."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.storage.repo import utcnow

from .conftest import HeaderVerifier, site_config
from .test_alerts import T0
from .test_commands import audits
from .transports import ID, TRANSPORTS, FakeClient, devices, listed, report, seen

H = {"X-Requested-With": "sensable"}
ADMIN = {**H, "X-Test-User": "admin@example.com"}
OP = {**H, "X-Test-User": "op@example.com"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
TH = ID["greenhouse_th"]
PLUG = ID["greenhouse_plug"]
# A device with a read-only relay, and a writable pulse without its two values.
P1 = "bench:p1"
P1_SPECS = {
    "relay": {"type": "binary", "access": 1, "value_on": "ON", "value_off": "OFF"},
    "pulse": {"type": "binary", "access": 7},
    "level": {"type": "numeric", "access": 1, "value_min": 0, "value_max": 100},
}


def url(dev: str, prop: str) -> str:
    return f"/api/v1/devices/{dev}/properties/{prop}/override"


def svc(c: TestClient) -> Any:
    return c.app.state.svc  # type: ignore[attr-defined]


def prop(c: TestClient, dev: str, name: str) -> dict[str, Any] | None:
    r = c.get(f"/api/v1/devices/{dev}", headers=VIEWER)
    assert r.status_code == 200, r.text
    return next((p for p in r.json()["properties"] if p["property"] == name), None)


def describe(c: TestClient) -> None:
    """The test site's devices and P1, all listed."""
    devices(c)
    seen(c, P1, "p1", specs=P1_SPECS)
    listed(c, [*ID.values(), P1])


@contextmanager
def started(settings: Settings, control: bool = True) -> Iterator[TestClient]:
    app = create_app(
        settings.model_copy(update={"transports": ["bench", "bench_other"]}),
        site_config(features={"control": control, "pairing": False}),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        svc(c).transports.connection("bench").client = FakeClient()
        svc(c).transports.connection("bench_other").client = FakeClient()
        describe(c)
        yield c


@pytest.fixture
def c(settings: Settings) -> Iterator[TestClient]:
    with started(settings) as client:
        yield client


def events(c: TestClient) -> list[tuple[str, Any]]:
    seen_events: list[tuple[str, Any]] = []
    publish = svc(c).bus.publish

    def spy(event: str, data: Any) -> None:
        seen_events.append((event, data))
        publish(event, data)

    svc(c).bus.publish = spy
    return seen_events


def readings(c: TestClient, dev: str, name: str) -> list[float]:
    now = utcnow()
    points = c.portal.call(
        svc(c).storage.readings_raw,
        dev,
        name,
        now - timedelta(hours=1),
        now + timedelta(hours=1),
        100,
    )
    return [p.value for p in points]


# ---------------------------------------------------------------- criterion 14


def test_an_admin_sets_and_clears_an_override(c: TestClient) -> None:
    before = prop(c, TH, "temperature")
    assert before is not None and before["source"] == "self-description"
    assert before["override"] is None
    published = events(c)
    r = c.put(url(TH, "temperature"), json={"label": "Soil", "unit": "K"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    after = prop(c, TH, "temperature")
    assert after is not None
    assert (after["label"], after["unit"]) == ("Soil", "K")
    assert after["source"] == "self-description"
    assert after["override"] == {"label": "Soil", "unit": "K"}
    assert ("catalog", {"count": 1}) in published
    r = c.delete(url(TH, "temperature"), headers=ADMIN)
    assert r.status_code == 204, r.text
    assert prop(c, TH, "temperature") == before
    rows = [a for a in audits(c) if a["action"].startswith("property_override.")]
    assert [(a["action"], a["target"], a["detail"]) for a in rows] == [
        ("property_override.set", f"{TH}|temperature", {"label": "Soil", "unit": "K"}),
        ("property_override.delete", f"{TH}|temperature", None),
    ]
    assert published.count(("catalog", {"count": 1})) == 2


# ---------------------------------------------------------------- criterion 40


def below(c: TestClient, dev: str, name: str) -> Any:
    p = prop(c, dev, name)
    assert p is not None
    return p["below"]


def test_below_gives_each_named_field_from_the_spec_below(c: TestClient) -> None:
    assert below(c, P1, "relay") is None
    body = {"label": "Pump", "unit": "W", "value_on": "1", "settable": True}
    r = c.put(url(P1, "relay"), json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    expected = {"label": None, "unit": None, "value_on": "ON", "settable": False}
    assert r.json()["below"] == expected
    assert below(c, P1, "relay") == expected
    c.put(url(P1, "pulse"), json={"settable": False}, headers=ADMIN)
    assert below(c, P1, "pulse") == {"settable": True}
    c.delete(url(P1, "relay"), headers=ADMIN)
    assert below(c, P1, "relay") is None


def test_a_put_replaces_the_whole_override(c: TestClient) -> None:
    c.put(url(TH, "temperature"), json={"label": "Soil", "unit": "K"}, headers=ADMIN)
    r = c.put(url(TH, "temperature"), json={"label": "Bed"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    after = prop(c, TH, "temperature")
    assert after is not None and after["override"] == {"label": "Bed"}
    assert after["unit"] == "°C"


def test_null_overrides_a_field_to_none(c: TestClient) -> None:
    r = c.put(url(TH, "temperature"), json={"unit": None}, headers=ADMIN)
    assert r.status_code == 200, r.text
    after = prop(c, TH, "temperature")
    assert after is not None and after["unit"] is None
    assert after["override"] == {"unit": None}


def test_settable_sets_and_clears_the_settable_bit(c: TestClient) -> None:
    r = c.put(url(PLUG, "state"), json={"settable": False}, headers=ADMIN)
    assert r.status_code == 200, r.text
    after = prop(c, PLUG, "state")
    assert after is not None and not after["writable"] and after["access"] == 5
    c.put(url(P1, "relay"), json={"settable": True}, headers=ADMIN)
    relay = prop(c, P1, "relay")
    assert relay is not None and relay["writable"] and relay["access"] == 3


def test_a_value_on_override_changes_the_stored_reading(c: TestClient) -> None:
    report(c, PLUG, {"state": "1"})
    assert readings(c, PLUG, "state") == []
    r = c.put(url(PLUG, "state"), json={"value_on": "1", "value_off": "0"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    report(c, PLUG, {"state": "1"})
    assert readings(c, PLUG, "state") == [1.0]


def test_a_unit_override_leaves_the_derived_properties(c: TestClient) -> None:
    assert prop(c, TH, "dew_point") is not None
    for body in ({"unit": "K"}, {"unit": None}):
        r = c.put(url(TH, "temperature"), json=body, headers=ADMIN)
        assert r.status_code == 200, r.text
        dew = prop(c, TH, "dew_point")
        assert dew is not None and dew["source"] == "derived" and dew["override"] is None


def test_an_inferred_property_reads_as_inference(c: TestClient) -> None:
    report(c, "spare:i1", {"co2": 400})
    co2 = prop(c, "spare:i1", "co2")
    assert co2 is not None and co2["source"] == "inference"


def test_an_override_on_an_inferred_property_applies_after_a_restart(settings: Settings) -> None:
    with started(settings) as c:
        report(c, "spare:i1", {"co2": 400})
        r = c.put(url("spare:i1", "co2"), json={"label": "CO₂", "unit": "ppm"}, headers=ADMIN)
        assert r.status_code == 200, r.text
    with started(settings) as c:
        assert prop(c, "spare:i1", "co2") is None
        report(c, "spare:i1", {"co2": 410})
        co2 = prop(c, "spare:i1", "co2")
        assert co2 is not None
        assert (co2["label"], co2["unit"], co2["source"]) == ("CO₂", "ppm", "inference")


def test_a_device_seen_keeps_inferred_specs_and_their_override(c: TestClient) -> None:
    report(c, TH, {"soil": 12})
    c.put(url(TH, "soil"), json={"label": "Soil moisture"}, headers=ADMIN)
    devices(c, ["greenhouse_th"])
    soil = prop(c, TH, "soil")
    assert soil is not None and soil["label"] == "Soil moisture" and soil["source"] == "inference"


def test_a_described_override_survives_a_restart(settings: Settings) -> None:
    with started(settings) as c:
        c.put(url(TH, "temperature"), json={"label": "Soil"}, headers=ADMIN)
    with started(settings) as c:
        t = prop(c, TH, "temperature")
        assert t is not None and t["label"] == "Soil" and t["override"] == {"label": "Soil"}


def test_an_override_is_never_stored_in_the_device_row(c: TestClient) -> None:
    c.put(url(TH, "temperature"), json={"label": "Soil"}, headers=ADMIN)
    rows = {r["id"]: r for r in c.portal.call(svc(c).storage.list_devices)}
    assert rows[TH]["properties"]["temperature"].get("label") != "Soil"


def test_a_harmless_override_is_not_refused_for_what_the_lower_layers_lack(c: TestClient) -> None:
    r = c.put(url(P1, "pulse"), json={"label": "Pulse"}, headers=ADMIN)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- criterion 15


CMD = f"/api/v1/devices/{P1}/commands"


def test_a_command_to_a_property_made_settable_is_accepted(c: TestClient) -> None:
    body = {"property": "relay", "value": "ON"}
    assert c.post(CMD, json=body, headers=OP).status_code == 422
    c.put(url(P1, "relay"), json={"settable": True}, headers=ADMIN)
    r = c.post(CMD, json=body, headers=OP)
    assert r.status_code == 202, r.text
    assert c.post(CMD, json=body, headers=VIEWER).status_code == 403


def test_a_command_to_a_property_made_settable_is_refused_with_control_off(
    settings: Settings,
) -> None:
    with started(settings, control=False) as c:
        c.put(url(P1, "relay"), json={"settable": True}, headers=ADMIN)
        r = c.post(CMD, json={"property": "relay", "value": "ON"}, headers=OP)
        assert r.status_code == 403, r.text


def test_a_settable_config_override_makes_a_remote_setting(c: TestClient) -> None:
    r = c.put(url(P1, "level"), json={"settable": True, "category": "config"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c.post(CMD, json={"property": "level", "value": 10}, headers=OP)
    assert r.status_code == 422, r.text
    r = c.put(f"/api/v1/devices/{P1}/remote-settings/level", json={"value": 10}, headers=OP)
    assert r.status_code == 202, r.text


# ---------------------------------------------------------------- criterion 38: refusals


@pytest.mark.parametrize("who", [OP, VIEWER])
def test_a_non_admin_gets_403_before_the_body_is_checked(
    c: TestClient, who: dict[str, str]
) -> None:
    assert c.put(url(TH, "temperature"), json={"bogus": 1}, headers=who).status_code == 403
    assert c.delete(url(TH, "temperature"), headers=who).status_code == 403


def test_an_unknown_device_is_404(c: TestClient) -> None:
    assert c.put(url("bench:nope", "x"), json={"label": "x"}, headers=ADMIN).status_code == 404
    assert c.delete(url("bench:nope", "x"), headers=ADMIN).status_code == 404


def test_a_device_not_listed_is_409(c: TestClient) -> None:
    c.put(url(P1, "relay"), json={"label": "Relay"}, headers=ADMIN)
    listed(c, list(ID.values()))
    r = c.put(url(P1, "relay"), json={"label": "x"}, headers=ADMIN)
    assert r.status_code == 409, r.text
    assert r.json()["detail"] == "device is not in its transport's device list"
    assert c.delete(url(P1, "relay"), headers=ADMIN).status_code == 409


def test_a_property_the_device_does_not_have_is_404(c: TestClient) -> None:
    r = c.put(url(TH, "co2"), json={"label": "x"}, headers=ADMIN)
    assert r.status_code == 404, r.text


def test_a_derived_property_is_409(c: TestClient) -> None:
    r = c.put(url(TH, "dew_point"), json={"label": "x"}, headers=ADMIN)
    assert r.status_code == 409, r.text


def test_a_delete_with_nothing_stored_is_404(c: TestClient) -> None:
    assert c.delete(url(TH, "temperature"), headers=ADMIN).status_code == 404


def named(r: Any) -> set[str]:
    """The fields a 422 names: the second part of each error's `loc`, or `body` for the body."""
    return {e["loc"][1] if len(e["loc"]) > 1 else e["loc"][0] for e in r.json()["errors"]}


def test_an_invalid_body_is_422_before_an_unknown_device(c: TestClient) -> None:
    r = c.put(url("bench:nope", "x"), json={"bogus": 1}, headers=ADMIN)
    assert r.status_code == 422, r.text


def test_a_device_not_listed_is_409_before_an_unknown_property(c: TestClient) -> None:
    listed(c, list(ID.values()))
    assert c.put(url(P1, "nope"), json={"label": "x"}, headers=ADMIN).status_code == 409
    assert c.delete(url(P1, "relay"), headers=ADMIN).status_code == 409


def test_an_unknown_property_is_404_before_the_produced_spec_is_checked(c: TestClient) -> None:
    r = c.put(url(TH, "co2"), json={"value_min": 10, "value_max": 5}, headers=ADMIN)
    assert r.status_code == 404, r.text


def test_a_derived_property_is_409_before_the_produced_spec_is_checked(c: TestClient) -> None:
    r = c.put(url(TH, "dew_point"), json={"type": "binary"}, headers=ADMIN)
    assert r.status_code == 409, r.text


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"bogus": 1}, "bogus"),
        ({}, "body"),
        ({"label": 5}, "label"),
        ({"type": None}, "type"),
        ({"settable": None}, "settable"),
        ({"type": "list"}, "type"),
        ({"category": "other"}, "category"),
        (b'{"value_min": NaN}', "value_min"),
        (b'{"value_max": Infinity}', "value_max"),
        ({"value_step": 0}, "value_step"),
        ({"value_step": -1}, "value_step"),
        ({"value_min": "5"}, "value_min"),
        ({"value_max": True}, "value_max"),
        ({"value_step": "2"}, "value_step"),
        ({"value_step": True}, "value_step"),
        ({"value_min": 10**400}, "value_min"),
        ({"label": ""}, "label"),
        ({"label": "x" * 61}, "label"),
        ({"unit": ""}, "unit"),
        ({"unit": "x" * 17}, "unit"),
        ({"values": []}, "values"),
        ({"values": list(range(65))}, "values"),
        ({"values": [True]}, "values"),
        ({"values": [""]}, "values"),
        ({"values": ["x" * 65]}, "values"),
        ({"value_on": ["a"]}, "value_on"),
        ({"value_off": "x" * 65}, "value_off"),
        ({"value_on": ""}, "value_on"),
    ],
)
def test_an_invalid_body_is_422_naming_the_field(
    c: TestClient, body: dict[str, Any] | bytes, field: str
) -> None:
    if isinstance(body, bytes):  # JSON's non-finite numbers, which httpx will not write
        headers = {**ADMIN, "Content-Type": "application/json"}
        r = c.put(url(TH, "temperature"), content=body, headers=headers)
    else:
        r = c.put(url(TH, "temperature"), json=body, headers=ADMIN)
    assert r.status_code == 422, r.text
    assert named(r) == {field}


@pytest.mark.parametrize(
    ("dev", "name", "body", "field"),
    [
        (TH, "temperature", {"value_min": 10, "value_max": 5}, "value_max"),
        (TH, "temperature", {"type": "binary"}, "type"),
        (TH, "temperature", {"type": "enum"}, "type"),
        (PLUG, "state", {"value_on": None}, "value_on"),
        (TH, "temperature_units", {"values": None}, "values"),
    ],
)
def test_an_override_producing_an_invalid_spec_is_422(
    c: TestClient, dev: str, name: str, body: dict[str, Any], field: str
) -> None:
    r = c.put(url(dev, name), json=body, headers=ADMIN)
    assert r.status_code == 422, r.text
    assert named(r) == {field}


# ------------------------------------------------- the rest of "How an override is held" (#222)


# A device with an enum and a text property, an enum without values, and diagnostic properties.
P2 = "bench:p2"
P2_SPECS = {
    "mode": {"type": "enum", "access": 1, "values": ["eco", "boost"]},
    "note": {"type": "text", "access": 1},
    "preset": {"type": "enum", "access": 1},
    "battery": {"type": "numeric", "access": 1, "unit": "%", "category": "diagnostic"},
    "linkquality": {"type": "numeric", "access": 1, "category": "diagnostic"},
    "voltage": {"type": "numeric", "access": 1, "unit": "mV", "category": "diagnostic"},
}
CMD2 = f"/api/v1/devices/{P2}/commands"


@pytest.fixture
def c2(c: TestClient) -> TestClient:
    seen(c, P2, "p2", specs=P2_SPECS)
    listed(c, [*ID.values(), P1, P2])
    return c


def test_an_alert_rule_reads_the_resolved_unit(c: TestClient) -> None:
    fired: list[Any] = []

    async def capture(ev: Any) -> None:
        fired.append(ev)

    svc(c).alerts.listeners = [capture]
    r = c.put(url(TH, "temperature"), json={"unit": "K"}, headers=ADMIN)
    assert r.status_code == 200, r.text
    report(c, TH, {"temperature": 3.5}, at=T0)  # the test site's "Greenhouse too cold", for 10m
    c.portal.call(svc(c).alerts.tick, T0 + timedelta(minutes=11))
    assert [(e.kind, e.unit) for e in fired] == [("fired", "K")]


@pytest.mark.parametrize(
    ("name", "body", "diagnostic"),
    [
        ("battery", {"category": None}, True),
        ("linkquality", {"category": None}, True),
        ("voltage", {"category": None}, True),
        ("voltage", {"category": None, "unit": "V"}, False),
    ],
)
def test_diagnostic_follows_the_name_and_the_voltage_unit_past_an_override(
    c2: TestClient, name: str, body: dict[str, Any], diagnostic: bool
) -> None:
    r = c2.put(url(P2, name), json=body, headers=ADMIN)
    assert r.status_code == 200, r.text
    got = prop(c2, P2, name)
    assert got is not None and got["diagnostic"] is diagnostic


def test_a_text_property_made_settable_is_still_refused_for_commands(c2: TestClient) -> None:
    r = c2.put(url(P2, "note"), json={"settable": True}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c2.post(CMD2, json={"property": "note", "value": "hello"}, headers=OP)
    assert r.status_code == 422, r.text
    assert "text" in r.json()["detail"]


def test_an_enum_property_made_settable_takes_commands(c2: TestClient) -> None:
    body = {"property": "mode", "value": "boost"}
    assert c2.post(CMD2, json=body, headers=OP).status_code == 422
    r = c2.put(url(P2, "mode"), json={"settable": True}, headers=ADMIN)
    assert r.status_code == 200, r.text
    r = c2.post(CMD2, json=body, headers=OP)
    assert r.status_code == 202, r.text
    r = c2.post(CMD2, json={"property": "mode", "value": "turbo"}, headers=OP)
    assert r.status_code == 422, r.text


def test_a_stored_override_is_not_checked_again_when_a_lower_layer_changes(c: TestClient) -> None:
    r = c.put(url(P1, "level"), json={"value_min": 50}, headers=ADMIN)
    assert r.status_code == 200, r.text
    seen(c, P1, "p1", specs={**P1_SPECS, "level": {**P1_SPECS["level"], "value_max": 10}})
    got = prop(c, P1, "level")
    assert got is not None
    assert (got["value_min"], got["value_max"], got["override"]) == (50, 10, {"value_min": 50})
    r = c.put(url(P1, "level"), json={"value_min": 50}, headers=ADMIN)
    assert r.status_code == 422, r.text  # the same override, checked now, is refused


def test_a_harmless_override_on_an_enum_without_values_is_not_refused(c2: TestClient) -> None:
    r = c2.put(url(P2, "preset"), json={"label": "Preset"}, headers=ADMIN)
    assert r.status_code == 200, r.text


# ---------------------------------------------------------------- the checks, shared (phase 3a)


def test_the_field_checks_and_the_produced_spec_check_live_in_properties() -> None:
    """docs/specs/transports.md, "The meta's fields": both checks move to properties.py, so a
    transport's self-description is checked as an override is and imports nothing from the API;
    the produced-spec check answers the field and the reason rather than raising."""
    from pydantic import ValidationError

    from sensable import properties
    from sensable.api import schemas
    from sensable.properties import PropertySpec

    assert schemas.PropertyOverrideIn is properties.PropertyOverrideIn
    with pytest.raises(ValidationError):
        properties.PropertyOverrideIn.model_validate({"label": "x" * 61})

    def spec(**fields: Any) -> PropertySpec:
        return PropertySpec(property="p", name="p", **{"type": "numeric", **fields})

    check = properties.check_produced
    assert check({"value_min": 5}, spec(value_min=5, value_max=1)) == (
        "value_max",
        "is below value_min",
    )
    assert check({"type": "binary"}, spec(type="binary", value_on="ON")) == (
        "type",
        "a binary property needs value_on and value_off",
    )
    assert check({"values": None}, spec(type="enum")) == ("values", "an enum property needs values")
    assert check({"label": "x"}, spec(type="binary")) is None
    assert check({"value_max": 9}, spec(value_min=1, value_max=9)) is None
