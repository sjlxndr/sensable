# SPDX-License-Identifier: Apache-2.0
"""The generic JSON schema as Sensable reads it (docs/specs/transports.md, "The generic JSON
schema"; Phase 3a criteria 19 to 21 and 45 to 47, 51 and 52)."""

from __future__ import annotations

import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from sensable.config import Settings

from .conftest import (
    BASE,
    OP,
    deliver,
    device,
    feed,
    meta,
    mqtt,
    props,
    started,
    state,
    svc,
)

GOOD = {
    "name": "Shed sensor",
    "model": "ESP32-C3 + SHT41",
    "vendor": "DIY",
    "power_source": "battery",
    "delayed_writes": False,
    "properties": [
        {"property": "temperature", "type": "numeric", "unit": "°C"},
        {
            "property": "interval",
            "type": "numeric",
            "unit": "s",
            "category": "config",
            "settable": True,
            "value_min": 10,
            "value_max": 3600,
        },
    ],
}


def dropped(reason: str) -> float:
    v = REGISTRY.get_sample_value(
        "sensable_transport_dropped_total", {"transport": "generic", "reason": reason}
    )
    return v or 0.0


def messages(c: TestClient, device_id: str) -> int:
    return len(c.portal.call(svc(c).storage.list_messages, device_id, 1000, None))


# ---------------------------------------------------------------- criterion 19


def test_a_device_appears_on_its_first_state_with_inferred_specs(client: TestClient) -> None:
    state(client, "cellar", {"temperature": 11.5, "door": True})
    d = device(client, "generic:cellar")
    assert d["friendly_name"] == "cellar" and d["transport"] == "generic"
    assert d["in_catalog"] is True and d["state"] == {"temperature": 11.5, "door": True}
    p = props(client, "generic:cellar")
    assert p["temperature"]["source"] == "inference" and p["temperature"]["type"] == "numeric"
    assert p["door"]["type"] == "binary"


def test_a_device_appears_on_its_first_meta_with_its_described_specs(client: TestClient) -> None:
    meta(client, "shed", GOOD)
    d = device(client, "generic:shed")
    assert d["friendly_name"] == "Shed sensor" and d["in_catalog"] is True
    assert d["model"] == "ESP32-C3 + SHT41" and d["vendor"] == "DIY"
    assert d["power_source"] == "battery" and d["battery_powered"] is True
    assert d["state"] == {} and d["last_seen"] is None
    p = props(client, "generic:shed")
    assert p["temperature"]["source"] == "self-description" and p["temperature"]["unit"] == "°C"
    assert p["temperature"]["writable"] is False
    assert p["interval"]["writable"] is True and p["interval"]["category"] == "config"
    assert p["interval"]["value_min"] == 10 and p["interval"]["value_max"] == 3600


def test_an_empty_meta_clears_the_self_description(client: TestClient) -> None:
    meta(client, "shed", GOOD)
    state(client, "shed", {"temperature": 4.0, "humidity": 80})
    meta(client, "shed", b"")
    d = device(client, "generic:shed")
    assert d["friendly_name"] == "shed" and d["model"] is None
    p = props(client, "generic:shed")
    assert "interval" not in p
    assert p["humidity"]["source"] == "inference"
    state(client, "shed", {"temperature": 4.5})
    assert props(client, "generic:shed")["temperature"]["source"] == "inference"
    assert props(client, "generic:shed")["temperature"].get("unit") is None


def test_an_empty_meta_for_an_unknown_device_creates_nothing(client: TestClient) -> None:
    meta(client, "ghost", b"")
    assert svc(client).registry.get("generic:ghost") is None


def test_a_meta_without_a_name_names_the_device_by_its_id(client: TestClient) -> None:
    meta(client, "shed", {"model": "M"})
    assert device(client, "generic:shed")["friendly_name"] == "shed"


def test_a_meta_null_field_reads_as_left_out(client: TestClient) -> None:
    body = {
        "name": None,
        "model": None,
        "vendor": None,
        "power_source": None,
        "delayed_writes": None,
        "properties": [
            {"property": "temperature", "type": "numeric", "unit": None, "label": None},
        ],
    }
    meta(client, "shed", body)
    d = device(client, "generic:shed")
    assert d["friendly_name"] == "shed" and d["model"] is None
    t = props(client, "generic:shed")["temperature"]
    assert t["source"] == "self-description" and t.get("unit") is None


# ---------------------------------------------------------------- criterion 45


def _bad_entry(**fields: Any) -> dict[str, Any]:
    entry = {"property": "level", "type": "numeric", **fields}
    return {**GOOD, "properties": [*GOOD["properties"], entry]}


def _without(entry: dict[str, Any], key: str) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if k != key}


REFUSED: dict[str, Any] = {
    # A field an override bounds, outside that bound.
    "label-empty": _bad_entry(label=""),
    "label-long": _bad_entry(label="x" * 61),
    "label-not-text": _bad_entry(label=5),
    "unit-long": _bad_entry(unit="x" * 17),
    "type-unknown": _bad_entry(type="list"),
    "category-unknown": _bad_entry(category="other"),
    "value-min-text": _bad_entry(value_min="1"),
    "value-max-not-finite": b'{"properties": [{"property": "level", "type": "numeric", '
    b'"value_max": 1e999}]}',
    "value-step-zero": _bad_entry(value_step=0),
    "values-empty": _bad_entry(type="enum", values=[]),
    "values-too-many": _bad_entry(type="enum", values=list(range(65))),
    "values-object": _bad_entry(type="enum", values=[{"a": 1}]),
    "values-long-text": _bad_entry(type="enum", values=["x" * 65]),
    "value-on-empty": _bad_entry(type="binary", value_on="", value_off="OFF"),
    "value-on-list": _bad_entry(type="binary", value_on=[1], value_off="OFF"),
    "settable-text": _bad_entry(settable="yes"),
    # `type` missing or null; `settable` null.
    "type-missing": {**GOOD, "properties": [{"property": "level"}]},
    "type-null": _bad_entry(type=None),
    "settable-null": _bad_entry(settable=None),
    # The override's checks of the spec it produces.
    "min-above-max": _bad_entry(value_min=10, value_max=1),
    "binary-without-off": _bad_entry(type="binary", value_on="ON"),
    "binary-without-either": _bad_entry(type="binary"),
    "enum-without-values": _bad_entry(type="enum"),
    # `property` missing, outside the name bound or named twice.
    "property-missing": {**GOOD, "properties": [{"type": "numeric"}]},
    "property-empty": _bad_entry(property=""),
    "property-long": _bad_entry(property="p" * 65),
    "property-control": _bad_entry(property="a\x01b"),
    "property-not-text": _bad_entry(property=7),
    "property-twice": {**GOOD, "properties": [*GOOD["properties"], GOOD["properties"][0]]},
    # More than 64 entries.
    "too-many-entries": {
        **GOOD,
        "properties": [{"property": f"p{i}", "type": "numeric"} for i in range(65)],
    },
    "properties-not-a-list": {**GOOD, "properties": {"temperature": {}}},
    # `name` that clean_text refuses.
    "name-blank": {**GOOD, "name": "   "},
    "name-long": {**GOOD, "name": "n" * 61},
    "name-control": {**GOOD, "name": "Shed\x07"},
    "name-not-text": {**GOOD, "name": 5},
    # `model` or `vendor` not a string of 1 to 64 characters.
    "model-empty": {**GOOD, "model": ""},
    "model-long": {**GOOD, "model": "m" * 65},
    "model-not-text": {**GOOD, "model": 1},
    "vendor-empty": {**GOOD, "vendor": ""},
    "vendor-long": {**GOOD, "vendor": "v" * 65},
    # `power_source` other than battery or mains.
    "power-source-other": {**GOOD, "power_source": "solar"},
    # `delayed_writes` not a boolean, or true (until phase 3b).
    "delayed-writes-text": {**GOOD, "delayed_writes": "no"},
    "delayed-writes-true": {**GOOD, "delayed_writes": True},
    # A key not in the schema, at the top or in an entry.
    "unknown-top-key": {**GOOD, "colour": "red"},
    "unknown-entry-key": _bad_entry(access=7),
    "derived-entry-key": _bad_entry(derived=True),
    # Not a JSON object at all.
    "not-json": b"{not json",
    # Nested past the JSON decoder's recursion limit, well within the 64 KiB message limit.
    "nested-deep": b"[" * 60000,
    "not-an-object": [GOOD],
    "an-entry-not-an-object": {**GOOD, "properties": ["temperature"]},
}


@pytest.mark.parametrize("body", list(REFUSED.values()), ids=list(REFUSED))
def test_an_invalid_meta_is_refused_and_leaves_the_last_good_one(
    client: TestClient, body: Any, caplog: pytest.LogCaptureFixture
) -> None:
    meta(client, "shed", GOOD)
    before = dropped("parse")
    with caplog.at_level(logging.WARNING):
        meta(client, "shed", body)
    assert dropped("parse") == before + 1
    assert f"{BASE}/shed/meta" in caplog.text
    d = device(client, "generic:shed")
    assert d["friendly_name"] == "Shed sensor" and d["model"] == "ESP32-C3 + SHT41"
    p = props(client, "generic:shed")
    assert set(p) == {"temperature", "interval"}
    assert p["temperature"]["source"] == "self-description" and p["temperature"]["unit"] == "°C"


def test_an_invalid_meta_for_an_unknown_device_creates_nothing(client: TestClient) -> None:
    meta(client, "ghost", {**GOOD, "colour": "red"})
    assert svc(client).registry.get("generic:ghost") is None


def test_a_meta_entry_takes_every_field_an_override_takes(client: TestClient) -> None:
    entries = [
        {
            "property": "mode",
            "type": "enum",
            "values": ["eco", 2],
            "label": "Mode",
            "category": "config",
            "settable": True,
        },
        {"property": "relay", "type": "binary", "value_on": "ON", "value_off": False},
        {"property": "level", "type": "numeric", "value_step": 0.5, "category": "diagnostic"},
        {"property": "note", "type": "text", "settable": False},
    ]
    meta(client, "shed", {"power_source": "mains", "properties": entries})
    p = props(client, "generic:shed")
    assert p["mode"]["values"] == ["eco", 2] and p["mode"]["label"] == "Mode"
    assert p["mode"]["writable"] is True
    assert p["relay"]["value_on"] == "ON" and p["relay"]["value_off"] is False
    assert p["level"]["value_step"] == 0.5 and p["level"]["diagnostic"] is True
    assert p["note"]["writable"] is False and p["note"]["type"] == "text"


def test_delayed_is_false_for_every_generic_device(client: TestClient) -> None:
    meta(client, "shed", GOOD)
    dev = svc(client).registry.get("generic:shed")
    assert svc(client).transports.running("generic").delayed(dev) is False


# ---------------------------------------------------------------- criterion 21


@pytest.mark.parametrize(
    "topic",
    [
        f"{BASE}/bad id/state",
        f"{BASE}/{'a' * 49}/state",
        f"{BASE}/café/state",
        f"{BASE}/a.b/availability",
        f"{BASE}/a:b/meta",
    ],
    ids=["space", "too-long", "non-ascii", "dot", "colon"],
)
def test_an_id_outside_the_pattern_yields_nothing_and_is_counted(
    client: TestClient, topic: str
) -> None:
    before = dropped("parse")
    feed(client, topic, {"temperature": 1.0})
    assert dropped("parse") == before + 1
    assert list(svc(client).registry.by_id) == []


@pytest.mark.parametrize(
    "topic",
    [f"{BASE}/x/other", f"{BASE}/x/state/more", f"{BASE}/x", f"{BASE}/x/set", "elsewhere/x/state"],
)
def test_a_topic_other_than_the_three_yields_nothing_and_is_counted(
    client: TestClient, topic: str
) -> None:
    before = dropped("parse")
    deliver(client, topic, {"temperature": 1.0})
    assert dropped("parse") == before + 1
    assert list(svc(client).registry.by_id) == []


def test_it_subscribes_to_the_three_topics(client: TestClient) -> None:
    running = svc(client).transports.running("generic")
    assert sorted(s.filter for s in running.subscriptions()) == [
        f"{BASE}/+/availability",
        f"{BASE}/+/meta",
        f"{BASE}/+/state",
    ]


@pytest.mark.parametrize(
    "payload", [b"[1, 2]", b'"warm"', b"3", b"null", b"{oops", b"\xff", b"[" * 60000]
)
def test_a_state_that_is_not_a_json_object_yields_nothing_and_is_counted(
    client: TestClient, payload: bytes
) -> None:
    before = dropped("parse")
    state(client, "cellar", payload)
    assert dropped("parse") == before + 1
    assert svc(client).registry.get("generic:cellar") is None


def test_within_a_state_bad_values_and_keys_are_dropped_and_the_rest_read(
    client: TestClient,
) -> None:
    body = (
        b'{"temperature": 3.5, "nested": {"a": 1}, "list": [1], "": 1, "%s": 2, '
        b'"bell\\u0007": 3, "huge": 1e999, "mode": "eco", "door": false, "gone": null, '
        b'"%s": 4}' % (b"k" * 65, b"k" * 64)
    )
    state(client, "cellar", body)
    got = device(client, "generic:cellar")["state"]
    assert got == {
        "temperature": 3.5,
        "mode": "eco",
        "door": False,
        "gone": None,
        "k" * 64: 4,
    }


# ---------------------------------------------------------------- availability and criterion 46


@pytest.mark.parametrize(("payload", "expect"), [(b"online", "online"), (b"offline", "offline")])
def test_availability_reaches_the_device(client: TestClient, payload: bytes, expect: str) -> None:
    feed(client, f"{BASE}/cellar/availability", payload)
    assert device(client, "generic:cellar")["availability"] == expect


@pytest.mark.parametrize("payload", [b"ONLINE", b'{"state": "online"}', b"up", b""])
def test_any_other_availability_is_ignored(client: TestClient, payload: bytes) -> None:
    before = dropped("parse")
    feed(client, f"{BASE}/cellar/availability", payload)
    assert dropped("parse") == before
    assert svc(client).registry.get("generic:cellar") is None


def test_a_device_first_seen_by_availability_is_stored_and_survives_a_restart(
    settings: Settings,
) -> None:
    with started(settings) as c:
        feed(c, f"{BASE}/porch/availability", b"offline")
    with started(settings) as c:
        d = device(c, "generic:porch")
        assert d["in_catalog"] is True and d["availability"] == "offline"
        assert d["friendly_name"] == "porch" and d["transport"] == "generic"


# ---------------------------------------------------------------- criterion 47


def test_the_meta_name_names_the_device_and_a_shared_name_refers_to_neither(
    client: TestClient,
) -> None:
    meta(client, "shed", {"name": "  Shed  "})
    reg = svc(client).registry
    assert reg.get("generic:shed").friendly_name == "Shed"
    assert reg.get("Shed") is reg.get("generic:shed")
    meta(client, "barn", {"name": "Shed"})
    assert reg.get("generic:shed").name_shared and reg.get("generic:barn").name_shared
    assert reg.get("Shed") is None
    assert reg.get("generic:shed") is not None


# ---------------------------------------------------------------- criterion 20: writes


SWITCH = {"property": "relay", "type": "binary", "value_on": "ON", "value_off": "OFF"}


def test_a_command_publishes_on_set_and_a_later_state_confirms_it(client: TestClient) -> None:
    meta(client, "pump", {"properties": [{**SWITCH, "settable": True}]})
    state(client, "pump", {"relay": "OFF"})
    sent = mqtt(client)
    r = client.post(
        "/api/v1/devices/generic:pump/commands",
        json={"property": "relay", "value": "ON"},
        headers=OP,
    )
    assert r.status_code == 202, r.text
    assert sent.sent == [(f"{BASE}/pump/set", {"relay": "ON"})]
    state(client, "pump", {"relay": "ON"})
    out = client.get("/api/v1/commands", headers=OP).json()
    assert next(i for i in out if i["id"] == r.json()["intent"]["id"])["status"] == "applied"


def test_a_settings_change_publishes_on_set_and_a_later_state_confirms_it(
    client: TestClient,
) -> None:
    meta(client, "shed", GOOD)
    state(client, "shed", {"interval": 60})
    sent = mqtt(client)
    r = client.put(
        "/api/v1/devices/generic:shed/remote-settings/interval", json={"value": 120}, headers=OP
    )
    assert r.status_code == 202, r.text
    assert sent.sent == [(f"{BASE}/shed/set", {"interval": 120})]
    state(client, "shed", {"interval": 120})
    out = client.get("/api/v1/devices/generic:shed/remote-settings", headers=OP).json()
    assert out[0]["request"]["status"] == "applied"


def test_its_health_has_no_upstream_and_no_facts(client: TestClient) -> None:
    r = client.get("/api/v1/site", headers={"X-Requested-With": "sensable"})
    (entry,) = r.json()["transports"]
    assert entry["kind"] == "generic" and entry["title"] == "Generic MQTT"
    assert entry["upstream"] is None and entry["facts"] == []
    assert entry["experimental"] is False
    assert sorted(entry["capabilities"]) == ["commands", "settings"]


# ---------------------------------------------------------------- criterion 51: retained state


def test_a_retained_state_holding_nothing_new_is_a_republish(client: TestClient) -> None:
    meta(client, "shed", GOOD)
    state(client, "shed", {"interval": 60, "temperature": 5.0})
    mqtt(client)
    r = client.put(
        "/api/v1/devices/generic:shed/remote-settings/interval", json={"value": 60}, headers=OP
    )
    assert r.status_code == 202, r.text
    before = messages(client, "generic:shed")
    seen = device(client, "generic:shed")["last_seen"]
    state(client, "shed", {"interval": 60, "temperature": 5.0}, retained=True)
    out = client.get("/api/v1/devices/generic:shed/remote-settings", headers=OP).json()
    assert out[0]["request"]["status"] == "applied"
    assert messages(client, "generic:shed") == before
    assert device(client, "generic:shed")["last_seen"] == seen


def test_a_retained_state_carrying_another_value_is_a_report(client: TestClient) -> None:
    state(client, "shed", {"interval": 60, "temperature": 5.0})
    before = messages(client, "generic:shed")
    state(client, "shed", {"interval": 60, "temperature": 6.0}, retained=True)
    assert messages(client, "generic:shed") == before + 1
    assert device(client, "generic:shed")["state"]["temperature"] == 6.0


def test_a_retained_state_comparing_1_and_1_0_is_a_report(client: TestClient) -> None:
    state(client, "shed", {"level": 1})
    before = messages(client, "generic:shed")
    state(client, "shed", b'{"level": 1.0}', retained=True)
    assert messages(client, "generic:shed") == before + 1


def test_a_retained_state_with_a_new_key_is_a_report(client: TestClient) -> None:
    state(client, "shed", {"temperature": 5.0})
    before = messages(client, "generic:shed")
    state(client, "shed", {"temperature": 5.0, "humidity": 70}, retained=True)
    assert messages(client, "generic:shed") == before + 1


def test_the_same_state_sent_again_unretained_is_news(client: TestClient) -> None:
    state(client, "shed", {"temperature": 5.0})
    before = messages(client, "generic:shed")
    state(client, "shed", {"temperature": 5.0})
    assert messages(client, "generic:shed") == before + 1


# ---------------------------------------------------------------- criterion 52: 64 properties


def _keys(n: int, start: int = 0) -> dict[str, int]:
    return {f"k{i}": i for i in range(start, start + n)}


def test_a_device_holding_64_keys_gains_no_65th_before_and_after_a_restart(
    settings: Settings,
) -> None:
    with started(settings) as c:
        state(c, "busy", _keys(64))
        state(c, "busy", {"k64": 1, "k0": 50})
        held = device(c, "generic:busy")["state"]
        assert len(held) == 64 and "k64" not in held and held["k0"] == 50
    with started(settings) as c:
        state(c, "busy", {"k65": 1, "k1": 51})
        held = device(c, "generic:busy")["state"]
        assert len(held) == 64 and "k65" not in held and held["k1"] == 51


def test_a_first_state_of_more_than_64_keys_keeps_the_first_64(client: TestClient) -> None:
    state(client, "busy", _keys(70))
    held = device(client, "generic:busy")["state"]
    assert held == _keys(64)


def test_the_bound_counts_derived_values(client: TestClient) -> None:
    # A meta giving temperature in °C and humidity in % is what earns a device derived values.
    meta(
        client,
        "busy",
        {
            "properties": [
                {"property": "temperature", "type": "numeric", "unit": "°C"},
                {"property": "humidity", "type": "numeric", "unit": "%"},
            ]
        },
    )
    state(client, "busy", {"temperature": 20.0, "humidity": 50.0, **_keys(62)})
    held = device(client, "generic:busy")["state"]
    # The 64 reported keys are taken; the two values derived from them are added after.
    assert len(held) == 66 and {"dew_point", "absolute_humidity"} <= set(held)
    state(client, "busy", {"extra": 1})
    assert "extra" not in device(client, "generic:busy")["state"]


def test_a_retained_state_is_compared_after_the_bounds(client: TestClient) -> None:
    state(client, "busy", _keys(64))
    before = messages(client, "generic:busy")
    state(client, "busy", {**_keys(64), "k99": 1, "": 2}, retained=True)
    assert messages(client, "generic:busy") == before
