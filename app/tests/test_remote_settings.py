# SPDX-License-Identifier: Apache-2.0
"""Device control changes settings on remote devices (docs/specs/remote-settings.md)."""

from __future__ import annotations

import asyncio
import copy
import json
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.transports.zigbee2mqtt.catalog import zigbee_id

from .conftest import HeaderVerifier, bridge_devices, feed, site_config
from .test_commands import FakeClient
from .test_pairing import audits

T = "zigbee2mqtt"
H = {"X-Requested-With": "sensable"}
SENSOR = "zigbee:0xa4c1380000000001"
PLUG = "zigbee:0x282c020000000003"
OP = {**H, "X-Test-User": "op@example.com"}
ADMIN = {**H, "X-Test-User": "admin@example.com"}
VIEWER = {"X-Test-User": "viewer@example.com"}
LIST = f"/api/v1/devices/{SENSOR}/remote-settings"
T0 = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)

# Config exposes the fixture's sensor lacks, one per case Behavior 2 lists or leaves out.
EXTRA = [
    {"type": "binary", "name": "child_lock", "label": "Child lock", "property": "child_lock",
     "access": 7, "value_on": "LOCK", "value_off": "UNLOCK", "category": "config"},
    {"type": "binary", "name": "half_binary", "property": "half_binary", "access": 7,
     "value_on": True, "category": "config"},
    {"type": "numeric", "name": "set_only", "property": "set_only", "access": 2,
     "value_min": 0, "value_max": 10, "category": "config"},
    {"type": "text", "name": "nickname", "property": "nickname", "access": 7, "category": "config"},
    {"type": "numeric", "name": "report_interval", "label": "Report interval",
     "property": "report_interval", "access": 3, "value_step": 5, "value_max": 600, "unit": "s",
     "category": "config"},
    {"type": "numeric", "name": "plain", "property": "plain", "access": 7},
    {"type": "numeric", "name": "odd_level", "property": "odd_level", "access": 3,
     "value_min": 1, "value_max": 9, "value_step": 2, "category": "config"},
]  # fmt: skip


def catalog() -> list[dict[str, Any]]:
    devices = copy.deepcopy(bridge_devices())
    for d in devices:
        if zigbee_id(d["ieee_address"]) == SENSOR:
            d["definition"]["exposes"] += EXTRA
    return devices


def url(key: str, device: str = SENSOR) -> str:
    return f"/api/v1/devices/{device}/remote-settings/{key}"


class Stack:
    def __init__(self, c: TestClient) -> None:
        self.c = c
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.mqtt = FakeClient()
        self.svc.transports.connection("zigbee2mqtt").client = self.mqtt
        self.events: list[dict[str, Any]] = []
        publish = self.svc.bus.publish

        def spy(event: str, data: dict[str, Any]) -> None:
            if event == "remote-setting":
                self.events.append(json.loads(json.dumps(data, default=str)))
            publish(event, data)

        self.svc.bus.publish = spy
        self.remote = self.svc.remote
        self.now = T0
        self.remote.clock = lambda: self.now
        self.remote.resend_after = 60.0
        self.remote.max_sends = 10
        self.remote.limit = 86400.0

    def put(self, key: str, value: Any, headers: dict[str, str] = OP, device: str = SENSOR) -> Any:
        return self.c.put(url(key, device), json={"value": value}, headers=headers)

    def state(self, payload: dict[str, Any], name: str = "greenhouse_th") -> None:
        feed(self.c, f"{T}/{name}", payload)
        self.c.portal.call(self.remote.idle)

    def online(self, state: str = "online", name: str = "greenhouse_th") -> None:
        feed(self.c, f"{T}/{name}/availability", {"state": state})
        self.c.portal.call(self.remote.idle)

    def listing(self, headers: dict[str, str] = VIEWER) -> list[dict[str, Any]]:
        r = self.c.get(LIST, headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    def setting(self, key: str) -> dict[str, Any]:
        return next(s for s in self.listing() if s["key"] == key)

    def request(self, key: str) -> dict[str, Any]:
        req = self.setting(key)["request"]
        assert req is not None
        return req

    def sets(self) -> list[tuple[str, dict[str, Any]]]:
        return self.mqtt.sets()

    def later(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)

    def sweep(self) -> None:
        self.c.portal.call(self.remote.sweep)


def start(settings: Settings, cfg: SiteConfig | None = None) -> TestClient:
    app = create_app(
        settings,
        cfg or site_config(features={"control": True}),
        verifier=HeaderVerifier(),
        background=False,
    )
    return TestClient(app, base_url="https://sensable.test")


@pytest.fixture
def stack(settings: Settings) -> Iterator[Stack]:
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        s = Stack(c)
        s.state({"temperature": 20.0, "temperature_units": "celsius", "child_lock": "UNLOCK"})
        yield s


# ---------------------------------------------------------------- criterion 1
def test_lists_the_config_settings_with_state_and_set_access(stack: Stack) -> None:
    got = {s["key"]: s for s in stack.listing()}
    assert list(got) == [
        "temperature_units",
        "temperature_calibration",
        "humidity_calibration",
        "child_lock",
        "report_interval",
        "odd_level",
    ]
    assert got["temperature_units"] == {
        "key": "temperature_units",
        "label": "Temperature units",
        "type": "choice",
        "min": None,
        "max": None,
        "step": None,
        "unit": None,
        "choices": ["celsius", "fahrenheit"],
        "description": "Temperature units",
        "value": "celsius",
        "request": None,
    }
    cal = got["temperature_calibration"]
    assert (cal["type"], cal["min"], cal["max"], cal["step"], cal["unit"], cal["value"]) == (
        "number",
        -50,
        50,
        0.1,
        "°C",
        None,
    )
    assert got["child_lock"]["type"] == "boolean"
    assert got["child_lock"]["value"] is False
    assert got["report_interval"]["label"] == "Report interval"


def test_a_boolean_reads_true_false_or_null(stack: Stack) -> None:
    stack.state({"child_lock": "LOCK"})
    assert stack.setting("child_lock")["value"] is True
    stack.state({"child_lock": "SOMETHING"})
    assert stack.setting("child_lock")["value"] is None


def test_a_device_with_no_settings_lists_none(stack: Stack) -> None:
    r = stack.c.get(f"/api/v1/devices/{PLUG}/remote-settings", headers=VIEWER)
    assert [s["key"] for s in r.json()] == ["power_on_behavior", "led_brightness"]
    r = stack.c.get("/api/v1/devices/zigbee:0xa4c1380000000002/remote-settings", headers=VIEWER)
    keys = [s["key"] for s in r.json()]
    assert "temperature" not in keys and "battery" not in keys


def test_validation_takes_a_step_grid_from_zero_without_a_min(stack: Stack) -> None:
    assert stack.put("report_interval", 15).status_code == 202
    assert stack.put("report_interval", 17).status_code == 422


def test_validation_takes_a_step_grid_from_the_min(stack: Stack) -> None:
    assert stack.put("odd_level", 3).status_code == 202
    assert stack.put("odd_level", 2).status_code == 422


def test_confirms_a_number_without_a_step_within_a_millionth_of_it() -> None:
    from sensable.properties import PropertySpec
    from sensable.registry import Device
    from sensable.remote import confirms_by_spec

    dev = Device("d", "d")
    dev.properties["x"] = PropertySpec("x", "numeric", "x", access=7, category="config")
    assert confirms_by_spec(dev, "x", 1000.0, {"x": 1000.0009})
    assert not confirms_by_spec(dev, "x", 1000.0, {"x": 1000.0011})
    assert confirms_by_spec(dev, "x", 0.0, {"x": 0.0000009})
    assert not confirms_by_spec(dev, "x", 0.0, {"x": 0.0000011})


def test_confirms_within_less_than_half_a_step(stack: Stack) -> None:
    r = stack.put("temperature_calibration", 1.0)
    assert r.status_code == 202, r.text
    stack.state({"temperature_calibration": 1.05})
    assert stack.request("temperature_calibration")["status"] == "pending"
    stack.state({"temperature_calibration": 1.04})
    assert stack.request("temperature_calibration")["status"] == "applied"


# ---------------------------------------------------------------- criterion 2
def test_put_stores_audits_publishes_and_answers_202(stack: Stack) -> None:
    r = stack.put("temperature_units", "fahrenheit")
    assert r.status_code == 202, r.text
    req = r.json()
    assert set(req) == {"id", "device", "key", "value", "status", "made_at", "sends", "ended_at"}
    assert (req["device"], req["key"], req["value"], req["status"], req["sends"]) == (
        SENSOR,
        "temperature_units",
        "fahrenheit",
        "pending",
        1,
    )
    assert stack.sets() == [(f"{T}/greenhouse_th/set", {"temperature_units": "fahrenheit"})]
    row = audits(stack.c)[-1]
    assert (row["actor"], row["action"], row["target"]) == (
        "op@example.com",
        "remote_setting.set",
        SENSOR,
    )
    assert row["detail"] == {"key": "temperature_units", "value": "fahrenheit"}
    assert stack.events[-1]["id"] == req["id"] and "actor" not in stack.events[-1]
    assert stack.request("temperature_units")["id"] == req["id"]


def test_a_boolean_is_sent_as_the_expose_values(stack: Stack) -> None:
    assert stack.put("child_lock", True).status_code == 202
    assert stack.sets()[-1] == (f"{T}/greenhouse_th/set", {"child_lock": "LOCK"})
    stack.state({"child_lock": "LOCK"})
    assert stack.request("child_lock")["status"] == "applied"


def test_a_failed_send_ends_it_failed_with_503(stack: Stack) -> None:
    stack.svc.transports.connection("zigbee2mqtt").client = None
    r = stack.put("temperature_units", "fahrenheit")
    assert r.status_code == 503
    assert stack.request("temperature_units")["status"] == "failed"
    assert stack.request("temperature_units")["ended_at"] is not None


# ---------------------------------------------------------------- criterion 3
def test_a_matching_report_applies_it(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.state({"temperature": 20.5, "temperature_units": "fahrenheit"})
    req = stack.request("temperature_units")
    assert req["status"] == "applied" and req["ended_at"] is not None
    assert stack.events[-1]["status"] == "applied"


def test_a_republish_with_the_value_applies_it(stack: Stack) -> None:
    held = {"temperature_units": "celsius", "last_seen": "2026-12-06T11:59:00Z"}
    stack.state(held)
    stack.put("temperature_units", "celsius")
    stack.state(held)  # every key already held, with a string last_seen: a republish
    assert stack.request("temperature_units")["status"] == "applied"


def test_a_report_resends_only_after_the_gap(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.later(30)
    stack.state({"temperature": 20.1})
    assert len(stack.sets()) == 1
    stack.later(30)
    stack.state({"temperature": 20.2})
    assert len(stack.sets()) == 2
    assert stack.request("temperature_units")["sends"] == 2
    stack.state({"temperature": 20.3})
    assert len(stack.sets()) == 2


def test_a_republish_never_resends(stack: Stack) -> None:
    held = {"temperature": 20.0, "last_seen": "2026-12-06T11:59:00Z"}
    stack.state(held)
    stack.put("temperature_units", "fahrenheit")
    stack.later(120)
    stack.state(held)  # a republish
    assert len(stack.sets()) == 1


def test_availability_going_online_resends(stack: Stack) -> None:
    stack.online("offline")
    stack.put("temperature_units", "fahrenheit")
    stack.later(120)
    stack.online("online")
    assert len(stack.sets()) == 2
    stack.later(120)
    stack.online("online")  # already online: not a change
    assert len(stack.sets()) == 2


def test_the_limit_ends_it_not_confirmed(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.later(86399)
    stack.sweep()
    assert stack.request("temperature_units")["status"] == "pending"
    stack.later(2)
    stack.sweep()
    assert stack.request("temperature_units")["status"] == "not_confirmed"
    assert stack.events[-1]["status"] == "not_confirmed"


def test_a_second_request_replaces_the_first(stack: Stack) -> None:
    first = stack.put("temperature_units", "fahrenheit").json()
    second = stack.put("temperature_units", "celsius").json()
    replaced = [e for e in stack.events if e["id"] == first["id"]]
    assert replaced[-1]["status"] == "replaced"
    assert stack.request("temperature_units")["id"] == second["id"]


def test_turning_control_off_cancels_it(stack: Stack) -> None:
    assert stack.c.post("/api/v1/features/import", headers=ADMIN).status_code == 200
    stack.put("temperature_units", "fahrenheit")
    r = stack.c.patch("/api/v1/features", json={"control": False}, headers=ADMIN)
    assert r.status_code == 200
    assert stack.request("temperature_units")["status"] == "cancelled"


def test_starting_with_control_off_cancels_it(settings: Settings) -> None:
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        s = Stack(c)
        s.put("temperature_units", "fahrenheit")
    with start(settings, site_config(features={"control": False})) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        req = Stack(c).request("temperature_units")
        assert req["status"] == "cancelled"


def test_a_restart_keeps_it_pending(settings: Settings) -> None:
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        s = Stack(c)
        made = s.put("temperature_units", "fahrenheit").json()
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        s = Stack(c)
        assert s.request("temperature_units")["status"] == "pending"
        s.state({"temperature_units": "fahrenheit"})
        req = s.request("temperature_units")
        assert (req["id"], req["status"]) == (made["id"], "applied")


def test_a_device_leaving_the_list_cancels_it(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    feed(
        stack.c,
        f"{T}/bridge/devices",
        [d for d in catalog() if zigbee_id(d["ieee_address"]) != SENSOR],
    )
    stack.sweep()
    assert stack.remote.get(SENSOR, "temperature_units").status == "cancelled"


def test_a_report_before_the_first_send_does_not_send(stack: Stack) -> None:
    sent: list[int] = []

    async def write(dev: Any, key: str, value: Any) -> None:
        # A report handled between the store and the send: the request has not been sent.
        sent.append(1)
        if len(sent) == 1:
            stack.later(120)
            await stack.svc.transports.handle(f"{T}/greenhouse_th", b'{"temperature": 25.0}')

    transport = stack.svc.transports.running("zigbee2mqtt")
    original = transport.write
    transport.write = write
    stack.put("temperature_units", "fahrenheit")
    transport.write = original
    assert sent == [1] and stack.sets() == []


def test_max_sends_stops_the_resends(stack: Stack) -> None:
    stack.remote.max_sends = 2
    stack.put("temperature_units", "fahrenheit")
    for i in range(4):
        stack.later(60)
        stack.state({"temperature": 21.0 + i})
    assert len(stack.sets()) == 2
    assert stack.request("temperature_units")["status"] == "pending"


def test_a_resend_that_raises_stays_pending_and_uncounted(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.later(60)
    stack.mqtt.fail = RuntimeError("boom")
    stack.svc.transports.connection("zigbee2mqtt").client = None
    stack.state({"temperature": 21.0})
    req = stack.request("temperature_units")
    assert (req["status"], req["sends"]) == ("pending", 1)
    stack.svc.transports.connection("zigbee2mqtt").client = stack.mqtt
    stack.mqtt.fail = None
    stack.state({"temperature": 21.5})
    assert stack.request("temperature_units")["sends"] == 2


def test_a_resend_after_a_rename_uses_the_new_name(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    renamed = catalog()
    for d in renamed:
        if zigbee_id(d["ieee_address"]) == SENSOR:
            d["friendly_name"] = "shed_th"
    feed(stack.c, f"{T}/bridge/devices", renamed)
    stack.later(60)
    stack.state({"temperature": 22.0}, name="shed_th")
    assert stack.sets()[-1] == (f"{T}/shed_th/set", {"temperature_units": "fahrenheit"})


# ---------------------------------------------------------------- criterion 4
def test_a_viewer_may_not_change_one(stack: Stack) -> None:
    assert stack.put("temperature_units", "fahrenheit", headers=VIEWER | H).status_code == 403
    assert stack.sets() == [] and stack.setting("temperature_units")["request"] is None


def test_an_admin_holds_the_operator_role(stack: Stack) -> None:
    assert stack.put("temperature_units", "fahrenheit", headers=ADMIN).status_code == 202


def test_control_off_refuses(settings: Settings) -> None:
    with start(settings, site_config(features={"control": False})) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        s = Stack(c)
        assert s.put("temperature_units", "fahrenheit").status_code == 403
        assert s.sets() == [] and s.setting("temperature_units")["request"] is None


def test_csrf_header_required(stack: Stack) -> None:
    op_only = {"X-Test-User": "op@example.com"}
    r = stack.c.put(url("temperature_units"), json={"value": "fahrenheit"}, headers=op_only)
    assert r.status_code == 403
    assert stack.sets() == []


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("temperature_units", "kelvin"),
        ("temperature_calibration", 51),
        ("temperature_calibration", 0.05),
        ("temperature_calibration", True),
        ("temperature_calibration", "1"),
        ("child_lock", "LOCK"),
        ("child_lock", 1),
        ("temperature_calibration", -51),
        ("temperature_units", True),
    ],
)
def test_a_value_its_description_refuses_is_422(stack: Stack, key: str, value: Any) -> None:
    before = len(audits(stack.c))
    assert stack.put(key, value).status_code == 422
    assert stack.sets() == [] and stack.setting(key)["request"] is None
    assert len(audits(stack.c)) == before


def test_non_finite_numbers_are_422(stack: Stack) -> None:
    for raw in (b'{"value": NaN}', b'{"value": Infinity}', b'{"value": 1' + b"0" * 400 + b"}"):
        r = stack.c.put(
            url("temperature_calibration"),
            content=raw,
            headers={**OP, "Content-Type": "application/json"},
        )
        assert r.status_code == 422
    assert stack.sets() == []


@pytest.mark.parametrize("key", ["set_only", "nickname", "half_binary", "plain", "temperature"])
def test_a_key_not_listed_is_404(stack: Stack, key: str) -> None:
    assert stack.put(key, 1).status_code == 404
    assert stack.sets() == []


def test_an_unknown_or_hidden_device_is_404(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    assert stack.put("temperature_units", "celsius", device="0xdeadbeef").status_code == 404
    monkeypatch.setattr(stack.svc.device_settings, "hidden", lambda d: d.id == SENSOR)
    assert stack.put("temperature_units", "celsius").status_code == 404
    assert stack.sets() == []


def test_a_device_that_left_the_list_is_404(stack: Stack) -> None:
    feed(
        stack.c,
        f"{T}/bridge/devices",
        [d for d in catalog() if zigbee_id(d["ieee_address"]) != SENSOR],
    )
    assert stack.put("temperature_units", "fahrenheit").status_code == 404
    assert stack.sets() == []


def test_the_commands_route_refuses_a_setting(stack: Stack) -> None:
    before = len(audits(stack.c))
    r = stack.c.post(
        f"/api/v1/devices/{SENSOR}/commands",
        json={"property": "temperature_units", "value": "fahrenheit"},
        headers=OP,
    )
    assert r.status_code == 422
    assert "remote-settings" in r.json()["detail"]
    assert stack.sets() == [] and len(audits(stack.c)) == before


# ---------------------------------------------------------------- the whole-change gate
def test_a_setting_gone_from_the_device_ends_cancelled_and_the_report_is_recorded(
    stack: Stack,
) -> None:
    stack.put("temperature_units", "fahrenheit")
    gone = catalog()
    for d in gone:
        if zigbee_id(d["ieee_address"]) == SENSOR:
            d["definition"]["exposes"] = [
                e for e in d["definition"]["exposes"] if e.get("property") != "temperature_units"
            ]
    feed(stack.c, f"{T}/bridge/devices", gone)
    stack.later(60)
    stack.state({"temperature": 23.5})
    assert stack.remote.get(SENSOR, "temperature_units").status == "cancelled"
    assert len(stack.sets()) == 1
    assert stack.svc.registry.get(SENSOR).state["temperature"] == 23.5


def test_a_report_during_the_store_cannot_overwrite_the_new_request(stack: Stack) -> None:
    old = stack.put("temperature_units", "fahrenheit").json()
    save = stack.svc.storage.save_remote_request

    async def slow(row: dict[str, Any], audit: Any = None) -> None:
        if audit is not None:
            # The old request's value arrives while the new request is being stored. Bounded,
            # since a write for the old request would wait on the row this store holds.
            await asyncio.wait_for(
                stack.svc.transports.handle(
                    f"{T}/greenhouse_th", b'{"temperature_units": "fahrenheit"}'
                ),
                2,
            )
        await save(row, audit)

    stack.svc.storage.save_remote_request = slow
    new = stack.put("temperature_units", "celsius").json()
    stack.svc.storage.save_remote_request = save
    rows = stack.c.portal.call(stack.svc.storage.load_remote_settings)
    (row,) = [r for r in rows if r["key"] == "temperature_units"]
    assert row["id"] == new["id"] != old["id"]
    assert [e["status"] for e in stack.events if e["id"] == old["id"]][-1] == "replaced"


def test_a_resend_does_not_hold_up_ingest(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.later(60)
    release = asyncio.Event()
    transport = stack.svc.transports.running("zigbee2mqtt")

    async def hang(dev: Any, key: str, value: Any) -> None:
        await release.wait()

    transport.write = hang
    done = threading.Event()

    def report() -> None:
        feed(stack.c, f"{T}/greenhouse_th", {"temperature": 24.5})
        done.set()

    threading.Thread(target=report, daemon=True).start()
    try:
        assert done.wait(3), "ingest waited on the resend"
        assert stack.svc.registry.get(SENSOR).state["temperature"] == 24.5
    finally:
        stack.c.portal.call(release.set)
        stack.c.portal.call(stack.remote.idle)


def test_a_request_stored_but_never_sent_ends_failed_at_start(settings: Settings) -> None:
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        row = {
            "device_id": SENSOR,
            "key": "temperature_units",
            "id": "00000000-0000-0000-0000-000000000001",
            "value": "fahrenheit",
            "status": "pending",
            "made_at": T0,
            "sends": 0,
            "last_sent": None,
            "ended_at": None,
        }
        c.portal.call(c.app.state.svc.storage.save_remote_request, row)  # type: ignore[attr-defined]
    with start(settings) as c:
        feed(c, f"{T}/bridge/devices", catalog())
        assert Stack(c).request("temperature_units")["status"] == "failed"


def test_with_control_off_nothing_is_sent(stack: Stack) -> None:
    stack.put("temperature_units", "fahrenheit")
    stack.remote.enabled = lambda: False
    stack.later(60)
    stack.state({"temperature": 25.0})
    assert len(stack.sets()) == 1

    async def late() -> Any:
        dev = stack.svc.registry.get(SENSOR)
        return await stack.remote.request(dev, "temperature_units", "celsius", "op@example.com")

    with pytest.raises(Exception) as err:
        stack.c.portal.call(late)
    assert getattr(err.value, "status", None) == 403
    assert len(stack.sets()) == 1


def test_a_store_that_fails_leaves_the_earlier_request(stack: Stack) -> None:
    first = stack.put("temperature_units", "fahrenheit").json()

    async def broken(row: dict[str, Any], audit: Any = None) -> None:
        raise RuntimeError("database gone")

    save = stack.svc.storage.save_remote_request
    stack.svc.storage.save_remote_request = broken
    with pytest.raises(RuntimeError):
        stack.put("temperature_units", "celsius")
    stack.svc.storage.save_remote_request = save
    req = stack.request("temperature_units")
    assert (req["id"], req["status"]) == (first["id"], "pending")
    assert len(stack.sets()) == 1


def test_a_request_cancelled_while_stored_is_not_sent(stack: Stack) -> None:
    save = stack.svc.storage.save_remote_request

    async def slow(row: dict[str, Any], audit: Any = None) -> None:
        await save(row, audit)
        if audit is not None:
            stack.remote.enabled = lambda: False
            for req in [r for r in stack.remote._latest.values() if r.status == "pending"]:
                stack.remote._end(req, "cancelled")

    stack.svc.storage.save_remote_request = slow
    r = stack.put("temperature_units", "fahrenheit")
    stack.svc.storage.save_remote_request = save
    assert r.json()["status"] == "cancelled"
    assert stack.sets() == []
