# SPDX-License-Identifier: Apache-2.0
"""Rules that switch on/off controls from sensor readings (docs/specs/automations.md)."""

from __future__ import annotations

import asyncio
import copy
import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import aiomqtt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select, update

from sensable.api.app import create_app
from sensable.config import Settings, SiteConfig
from sensable.storage.repo import utcnow
from sensable.storage.tables import automation_outputs, kv

from .conftest import HeaderVerifier, site_config
from .test_commands import audits, describe
from .transports import DEVICES, ID, TRANSPORTS, available, message, report

T = "bench"
H = {"X-Requested-With": "sensable"}
ADMIN = {**H, "X-Test-User": "admin@example.com"}
OP = {**H, "X-Test-User": "op@example.com"}
VIEWER = {**H, "X-Test-User": "viewer@example.com"}
TH = ID["greenhouse_th"]  # greenhouse_th, the "lower" thermometer here
OUT = ID["outdoor_th"]  # outdoor_th, the "upper" one
PLUG = ID["greenhouse_plug"]  # greenhouse_plug
AUTO = f"/api/v1/devices/{PLUG}/automation"
OUTPUT = f"{AUTO}/state"
CMD = f"/api/v1/devices/{PLUG}/commands"
SET = f"{T}/greenhouse_plug/set"
NAMES = {TH: "greenhouse_th", OUT: "outdoor_th", PLUG: "greenhouse_plug"}


def catalog(*, without: str | None = None) -> list[dict[str, Any]]:
    """The test site's devices, with a binary setting on the plug (`child_lock`) for the
    refusal tests."""
    devices = [d for d in copy.deepcopy(DEVICES) if d["id"] != without]
    for d in devices:
        if d["id"] == PLUG:
            d["specs"].update(
                {
                    "child_lock": {
                        "type": "binary",
                        "access": 7,
                        "value_on": "LOCK",
                        "value_off": "UNLOCK",
                        "category": "config",
                    },
                    # Read-only, and writable without its two values: neither can be an output.
                    "overload": {
                        "type": "binary",
                        "access": 1,
                        "value_on": True,
                        "value_off": False,
                    },
                    "pulse": {"type": "binary", "access": 7},
                }
            )
    return devices


def config(control: bool = True, **devices: dict[str, Any]) -> SiteConfig:
    devs: dict[str, Any] = {
        "greenhouse_th": {"location": "greenhouse", "stale_after": "30m"},
        "outdoor_th": {"location": "porch"},
        "greenhouse_plug": {"location": "greenhouse"},
    }
    for name, extra in devices.items():
        devs[name] = {**devs[name], **extra}
    return site_config(features={"control": control}, devices=devs)


class FakeClient:
    """Stands in for aiomqtt's client: records each publish, raises when told to, and waits
    on ``gate`` when one is set."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.fail: Exception | None = None
        self.gate: asyncio.Event | None = None

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.fail is not None:
            raise self.fail
        if self.gate is not None:
            await self.gate.wait()
        self.sent.append((topic, json.loads(payload)))


class Rig:
    def __init__(self, c: TestClient) -> None:
        self.c = c
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.mqtt = FakeClient()
        self.svc.transports.connection("bench").client = self.mqtt
        self.svc.commands.resend_after = 3600.0  # no resends unless a test asks for them
        self.events: list[dict[str, Any]] = []
        publish = self.svc.bus.publish

        def spy(event: str, data: dict[str, Any]) -> None:
            if event == "automation":
                self.events.append(data)
            publish(event, data)

        self.svc.bus.publish = spy

    def report(self, dev: str, payload: dict[str, Any], at: datetime | None = None) -> None:
        report(self.c, dev, payload, at=at or utcnow())

    def avail(self, dev: str, state: str, at: datetime | None = None) -> None:
        available(self.c, dev, state, at=at or utcnow())

    def tick(self, at: datetime) -> None:
        self.c.portal.call(self.svc.automations.tick, at)

    def put(self, body: dict[str, Any], headers: dict[str, str] = ADMIN) -> Any:
        return self.c.put(OUTPUT, json=body, headers=headers)

    def rules(
        self, *rules: dict[str, Any], events: tuple[dict[str, Any], ...] = (), **over: Any
    ) -> dict[str, Any]:
        r = self.put(
            {
                "winner": "off",
                "fallback": "on",
                "rules": list(rules),
                "events": list(events),
                **over,
            }
        )
        assert r.status_code == 200, r.text
        out: dict[str, Any] = r.json()
        return out

    def output(self) -> dict[str, Any]:
        r = self.c.get(AUTO, headers=ADMIN)
        assert r.status_code == 200, r.text
        outs: list[dict[str, Any]] = r.json()
        return next(o for o in outs if o["property"] == "state")

    def sets(self) -> list[Any]:
        return [p["state"] for t, p in self.mqtt.sent if t == SET]

    def acted(self, action: str) -> list[dict[str, Any]]:
        return [r for r in audits(self.c) if r["action"] == action]


def rule(
    sensor: str = TH,
    op: str = "below",
    value: float = 12.8,
    to: str = "on",
    prop: str = "temperature",
    hold: int = 0,
) -> dict[str, Any]:
    return {"sensor": sensor, "property": prop, "op": op, "value": value, "hold": hold, "set": to}


LOWER_ON = rule()  # below 55 °F: heater on
UPPER_OFF = rule(OUT, "above", 18.3, "off")  # above 65 °F: heater off


@contextmanager
def started(settings: Settings, cfg: SiteConfig | None = None) -> Iterator[Rig]:
    app = create_app(
        settings,
        cfg or config(),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        describe(c, catalog())
        yield Rig(c)


@pytest.fixture
def rig(settings: Settings) -> Iterator[Rig]:
    with started(settings) as r:
        r.report(PLUG, {"state": "OFF"})
        yield r


# ---------------------------------------------------------------- criterion 1: wanted value


def test_a_holding_rule_sends_its_value(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    assert rig.sets() == []  # no reading yet: nothing holds
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == ["ON"]


def test_agreeing_rules_send_once(rig: Rig) -> None:
    rig.rules(LOWER_ON, rule(OUT, "below", 5.0, "on"))
    rig.report(OUT, {"temperature": 2.0})
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == ["ON"]


@pytest.mark.parametrize(("winner", "expected"), [("off", []), ("on", ["ON"])])
def test_the_winner_settles_a_disagreement(rig: Rig, winner: str, expected: list[str]) -> None:
    rig.rules(LOWER_ON, UPPER_OFF, winner=winner)
    rig.report(OUT, {"temperature": 20.0})
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == expected  # the plug is off: only "on" winning sends
    assert rig.output()["status"]["reason"] == "winner"


def test_no_rule_holding_leaves_the_output(rig: Rig) -> None:
    rig.rules(LOWER_ON, UPPER_OFF)
    rig.report(TH, {"temperature": 15.0})
    rig.report(OUT, {"temperature": 15.0})
    assert rig.sets() == []
    assert rig.output()["status"]["reason"] == "idle"


def test_an_offline_sensor_sends_the_fallback_over_a_holding_rule(rig: Rig) -> None:
    rig.report(PLUG, {"state": "ON"})
    rig.rules(LOWER_ON, UPPER_OFF, fallback="on")
    rig.report(OUT, {"temperature": 20.0})
    assert rig.sets() == ["OFF"]
    rig.report(PLUG, {"state": "OFF"})
    rig.avail(TH, "offline")
    assert rig.sets() == ["OFF", "ON"]
    status = rig.output()["status"]
    assert status["reason"] == "fallback" and status["sensor"] == TH


def test_a_stale_sensor_sends_the_fallback(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(LOWER_ON, fallback="on")
    rig.report(TH, {"temperature": 15.0}, t0)
    rig.tick(t0 + timedelta(minutes=29))
    assert rig.sets() == []
    rig.tick(t0 + timedelta(minutes=31))
    assert rig.sets() == ["ON"]


def test_a_removed_sensor_sends_the_fallback(rig: Rig) -> None:
    rig.rules(LOWER_ON, fallback="on")
    rig.report(TH, {"temperature": 15.0})
    describe(rig.c, catalog(without=TH))
    rig.tick(utcnow())
    assert rig.sets() == ["ON"]


def test_a_paused_output_at_its_fallback_is_sent_nothing(rig: Rig) -> None:
    rig.rules(LOWER_ON, fallback="on")
    rig.report(PLUG, {"state": "ON"})  # by hand: paused
    rig.report(PLUG, {"state": "OFF"})  # by hand again
    rig.avail(TH, "offline")
    assert rig.sets() == []
    assert rig.output()["status"]["reason"] == "paused"


def test_device_control_off_sends_nothing(settings: Settings) -> None:
    with started(settings, config(control=False)) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(TH, {"temperature": 10.0})
        assert rig.sets() == []
        assert rig.output()["status"]["reason"] == "control_off"


# ---------------------------------------------------------------- criterion 2: quiet ends with a report


def test_a_sensor_back_online_acts_only_on_its_next_report(rig: Rig) -> None:
    rig.report(PLUG, {"state": "ON"})
    rig.rules(rule(TH, "above", 18.0, "off"), fallback="on")
    rig.report(TH, {"temperature": 20.0})
    assert rig.sets() == ["OFF"]
    rig.report(PLUG, {"state": "OFF"})
    rig.avail(TH, "offline")
    assert rig.sets() == ["OFF", "ON"]
    rig.report(PLUG, {"state": "ON"})
    rig.avail(TH, "online")
    assert rig.sets() == ["OFF", "ON"]  # still at its fallback: the old 20 °C does not count
    rig.report(TH, {"temperature": 20.0})
    assert rig.sets() == ["OFF", "ON", "OFF"]


# ---------------------------------------------------------------- criterion 3: hold


def test_a_hold_waits_for_readings_to_stay_past_the_value(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(rule(hold=600))
    rig.report(TH, {"temperature": 10.0}, t0)
    rig.tick(t0 + timedelta(minutes=5))
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=6))
    assert rig.sets() == []
    rig.tick(t0 + timedelta(minutes=10, seconds=1))
    assert rig.sets() == ["ON"]


def test_a_reading_not_past_the_value_resets_the_hold(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(rule(hold=600))
    rig.report(TH, {"temperature": 10.0}, t0)
    rig.report(TH, {"temperature": 15.0}, t0 + timedelta(minutes=5))
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=6))
    rig.tick(t0 + timedelta(minutes=11))
    assert rig.sets() == []
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=9))
    rig.tick(t0 + timedelta(minutes=16, seconds=1))
    assert rig.sets() == ["ON"]


def test_the_sensor_going_quiet_resets_the_hold(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(rule(hold=600), fallback="off")
    rig.report(TH, {"temperature": 10.0}, t0)
    rig.avail(TH, "offline", t0 + timedelta(minutes=1))
    rig.avail(TH, "online", t0 + timedelta(minutes=1))
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=2))
    rig.tick(t0 + timedelta(minutes=10, seconds=30))
    assert rig.sets() == []
    rig.tick(t0 + timedelta(minutes=12, seconds=1))
    assert rig.sets() == ["ON"]


def test_a_save_resets_the_hold(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(rule(hold=600))
    rig.report(TH, {"temperature": 10.0}, t0)
    rig.rules(rule(hold=600))
    rig.tick(t0 + timedelta(minutes=11))
    assert rig.sets() == []
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(minutes=11))
    rig.tick(t0 + timedelta(minutes=21, seconds=1))
    assert rig.sets() == ["ON"]


# ---------------------------------------------------------------- criterion 4: sending


def test_an_output_already_at_the_wanted_value_is_sent_nothing(rig: Rig) -> None:
    rig.report(PLUG, {"state": "ON"})
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == []
    assert rig.output()["status"]["reason"] == "rule"


def test_a_pending_command_is_not_doubled(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0})
    rig.tick(utcnow())
    rig.report(TH, {"temperature": 9.5})
    assert rig.sets() == ["ON"]


def test_a_report_and_a_tick_at_once_send_once(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    svc = rig.svc

    async def both() -> None:
        topic, raw = message(TH, {"temperature": 10.0})
        await asyncio.gather(
            svc.transports.handle(topic, raw, utcnow()),
            svc.automations.tick(utcnow()),
        )
        await svc.automations.tick(utcnow())

    rig.c.portal.call(both)
    assert rig.sets() == ["ON"]


def test_a_quiet_output_device_is_sent_nothing(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.avail(PLUG, "offline")
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == []


def test_an_output_an_override_made_unwritable_is_sent_nothing(rig: Rig) -> None:
    """docs/specs/transports.md, criterion 15."""
    rig.rules(LOWER_ON)
    r = rig.c.put(
        f"/api/v1/devices/{PLUG}/properties/state/override", json={"settable": False}, headers=ADMIN
    )
    assert r.status_code == 200, r.text
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == []
    rig.c.delete(f"/api/v1/devices/{PLUG}/properties/state/override", headers=ADMIN)
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == ["ON"]


def test_a_hidden_output_is_listed_editable_and_sent_nothing(settings: Settings) -> None:
    with started(settings, config(greenhouse_plug={"hidden": True})) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(TH, {"temperature": 10.0})
        assert rig.sets() == []
        assert rig.output()["rules"][0]["sensor"] == TH


@pytest.mark.parametrize("who", [VIEWER, OP])
def test_a_hidden_output_is_404_but_for_an_admin(settings: Settings, who: dict[str, str]) -> None:
    with started(settings, config(greenhouse_plug={"hidden": True})) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(PLUG, {"state": "ON"})  # paused
        assert rig.c.get(AUTO, headers=who).status_code == 404
        assert rig.c.get(AUTO, headers=ADMIN).status_code == 200
        if who is OP:
            assert rig.c.post(f"{OUTPUT}/resume", headers=OP).status_code == 404
            assert rig.c.post(f"{OUTPUT}/resume", headers=ADMIN).status_code == 204


def test_a_report_from_a_plug_that_ignores_set_brings_no_try_sooner(rig: Rig) -> None:
    """#193: a plug that reports often is not tried at each report."""
    ends_quickly(rig)
    t0 = utcnow()
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0}, t0)
    assert rig.sets() == ["ON"]
    settle(rig)
    for s in (10, 20, 30, 40, 50):
        rig.report(PLUG, {"state": "OFF", "power": 0}, t0 + timedelta(seconds=s))
    assert rig.sets() == ["ON"]
    rig.tick(t0 + timedelta(seconds=61))
    assert rig.sets() == ["ON", "ON"]


def test_a_failed_publish_is_a_try_and_waits_its_step(rig: Rig) -> None:
    rig.mqtt.fail = aiomqtt.MqttError("Operation timed out")
    t0 = utcnow()
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0}, t0)
    rig.tick(t0 + timedelta(seconds=30))
    assert len(rig.acted("automation.set")) == 1
    rig.mqtt.fail = None
    rig.report(PLUG, {"state": "OFF", "power": 0}, t0 + timedelta(seconds=40))
    assert rig.sets() == []
    rig.tick(t0 + timedelta(seconds=61))
    assert rig.sets() == ["ON"]
    assert len(rig.acted("automation.set")) == 2


def test_each_send_is_audited_first_with_its_reason(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rule_id = rig.output()["rules"][0]["id"]
    rig.mqtt.fail = aiomqtt.MqttError("down")
    rig.report(TH, {"temperature": 10.0})
    rows = rig.acted("automation.set")
    assert [(r["actor"], r["target"], r["detail"]) for r in rows] == [
        ("sensable", PLUG, {"property": "state", "value": "ON", "reason": rule_id})
    ]
    assert rig.sets() == []  # written though the publish failed


def test_a_fallback_send_names_its_reason(rig: Rig) -> None:
    rig.rules(LOWER_ON, fallback="on")
    rig.avail(TH, "offline")
    assert [r["detail"]["reason"] for r in rig.acted("automation.set")] == ["fallback"]


def test_a_hand_switch_during_a_publish_leaves_the_command_replaced(rig: Rig) -> None:
    rig.report(PLUG, {"state": "ON"})
    rig.rules(rule(TH, "above", 18.0, "off"))
    gate = rig.c.portal.call(asyncio.Event)
    rig.mqtt.gate = gate
    topic, raw = message(TH, {"temperature": 20.0})
    pending = rig.c.portal.start_task_soon(rig.svc.transports.handle, topic, raw, utcnow())
    rig.c.portal.call(asyncio.sleep, 0.05)  # the send now waits on its publish
    rig.report(PLUG, {"state": "OFF"})  # by hand, while the OFF is on the wire
    rig.report(PLUG, {"state": "ON"})  # and back: a hand switch
    rig.c.portal.call(gate.set)
    pending.result(5)
    assert rig.sets() == ["OFF"]
    intents = [i for i in rig.svc.commands.list() if i.device == PLUG]
    assert [i.status for i in intents] == ["replaced"]
    pauses = len(rig.acted("automation.pause"))
    rig.report(PLUG, {"state": "OFF"})  # the device applies Sensable's OFF
    assert len(rig.acted("automation.pause")) == pauses


# ---------------------------------------------------------------- criterion 5: startup


def test_startup_acts_on_stored_readings_without_the_fallback(settings: Settings) -> None:
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.report(TH, {"temperature": 15.0})
        rig.rules(LOWER_ON, fallback="off")
        rig.mqtt.fail = aiomqtt.MqttError("down")
        rig.report(TH, {"temperature": 10.0})  # wants ON; the publish fails
    with started(settings) as rig:
        assert rig.sets() == []  # the client is set after startup's evaluation
        rig.tick(utcnow())
        assert rig.sets() == ["ON"]


def test_an_output_devices_first_report_after_startup_does_not_pause(
    settings: Settings,
) -> None:
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
    with started(settings) as rig:
        rig.report(PLUG, {"state": "ON"})
        assert rig.output()["paused_until"] is None
        rig.report(PLUG, {"state": "OFF"})
        assert rig.output()["paused_until"] is not None


def test_a_pause_left_unwritten_is_written_at_the_next_tick(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    record = rig.svc.storage.record_state

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database gone")

    rig.svc.storage.record_state = broken
    with pytest.raises(RuntimeError):
        rig.report(PLUG, {"state": "ON"})
    rig.svc.storage.record_state = record
    assert rig.acted("automation.pause") == []
    rig.tick(utcnow())
    assert len(rig.acted("automation.pause")) == 1


# ---------------------------------------------------------------- criterion 6: triggers


def test_a_save_evaluates(rig: Rig) -> None:
    rig.report(TH, {"temperature": 10.0})
    rig.rules(LOWER_ON)
    assert rig.sets() == ["ON"]


def test_a_rule_naming_its_sensor_by_name_stores_the_id_and_acts_on_it(rig: Rig) -> None:
    out = rig.rules(rule(NAMES[TH]))
    assert out["rules"][0]["sensor"] == TH
    assert rig.output()["rules"][0]["sensor"] == TH
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == ["ON"]


def test_an_availability_change_evaluates(rig: Rig) -> None:
    rig.rules(LOWER_ON, fallback="on")
    rig.avail(TH, "offline")
    assert rig.sets() == ["ON"]


def test_a_resume_evaluates(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(PLUG, {"state": "ON"})
    rig.report(PLUG, {"state": "OFF"})  # paused
    rig.report(TH, {"temperature": 10.0})
    assert rig.sets() == []
    assert rig.c.post(f"{OUTPUT}/resume", headers=OP).status_code == 204
    assert rig.sets() == ["ON"]


def test_turning_device_control_on_acts_at_the_next_tick(settings: Settings) -> None:
    with started(settings, config(control=False)) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(TH, {"temperature": 10.0})
        assert rig.c.post("/api/v1/features/import", headers=ADMIN).status_code == 200
        r = rig.c.patch("/api/v1/features", json={"control": True}, headers=ADMIN)
        assert r.status_code == 200
        assert rig.sets() == []
        rig.tick(utcnow())
        assert rig.sets() == ["ON"]


# ---------------------------------------------------------------- criterion 7: hand switch


def test_a_hand_switch_pauses_the_output(rig: Rig) -> None:
    rig.rules(LOWER_ON, pause_for=1800)
    before = utcnow()
    rig.report(PLUG, {"state": "ON"})
    until = datetime.fromisoformat(rig.output()["paused_until"])
    assert before + timedelta(minutes=30) <= until <= utcnow() + timedelta(minutes=30)
    rows = rig.acted("automation.pause")
    assert [(r["actor"], r["target"]) for r in rows] == [("sensable", PLUG)]
    assert rows[0]["detail"]["property"] == "state" and rows[0]["detail"]["value"] == "ON"
    rig.report(TH, {"temperature": 20.0})
    rig.rules(LOWER_ON, rule(TH, "above", 18.0, "off"), pause_for=1800)
    assert rig.sets() == []


def test_a_hand_switch_ends_a_pending_app_command(rig: Rig) -> None:
    rig.report(PLUG, {"state": "ON"})
    rig.rules(LOWER_ON)
    assert rig.c.post(CMD, json={"property": "state", "value": "ON"}, headers=OP).status_code == 202
    rig.report(PLUG, {"state": "OFF"})  # by hand, while the app's ON is pending
    assert rig.output()["paused_until"] is not None
    intents = [i for i in rig.svc.commands.list() if i.device == PLUG]
    assert [i.status for i in intents] == ["replaced"]


def test_a_report_applying_sensables_command_does_not_pause(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0})
    rig.report(PLUG, {"state": "ON"})
    assert rig.output()["paused_until"] is None


@pytest.mark.parametrize("online_first", [True, False])
def test_the_first_report_after_offline_does_not_pause(rig: Rig, online_first: bool) -> None:
    rig.rules(LOWER_ON)
    rig.avail(PLUG, "offline")
    if online_first:
        rig.avail(PLUG, "online")
    rig.report(PLUG, {"state": "ON"})
    assert rig.output()["paused_until"] is None


def test_the_first_report_after_stale_does_not_pause_before_any_tick(settings: Settings) -> None:
    with started(settings, config(greenhouse_plug={"stale_after": "10m"})) as rig:
        t0 = utcnow()
        rig.report(PLUG, {"state": "OFF"}, t0)
        rig.rules(LOWER_ON)
        rig.report(PLUG, {"state": "ON"}, t0 + timedelta(minutes=11))
        assert rig.output()["paused_until"] is None


def test_nothing_pauses_while_device_control_is_off(settings: Settings) -> None:
    with started(settings, config(control=False)) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(PLUG, {"state": "ON"})
        assert rig.output()["paused_until"] is None


def test_a_late_report_for_an_unconfirmed_command_does_not_pause(rig: Rig) -> None:
    rig.svc.commands.resend_after = 0.05
    rig.svc.commands.max_sends = 1
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0})
    rig.c.portal.call(asyncio.sleep, 0.2)  # the ON ends not confirmed
    rig.report(PLUG, {"state": "ON"})
    assert rig.output()["paused_until"] is None


def test_an_old_unconfirmed_command_does_not_hide_a_hand_switch(rig: Rig) -> None:
    rig.svc.commands.resend_after = 0.05
    rig.svc.commands.max_sends = 1
    rig.svc.commands.keep_ended = 0.1
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0})
    rig.c.portal.call(asyncio.sleep, 0.4)  # ended, and past the keep time
    rig.report(PLUG, {"state": "ON"})
    assert rig.output()["paused_until"] is not None


def test_a_hand_switch_replaces_an_existing_pause(rig: Rig) -> None:
    rig.rules(LOWER_ON, pause_for=60)
    rig.report(PLUG, {"state": "ON"})
    first = datetime.fromisoformat(rig.output()["paused_until"])
    rig.c.portal.call(asyncio.sleep, 0.05)
    rig.report(PLUG, {"state": "OFF"})
    assert datetime.fromisoformat(rig.output()["paused_until"]) > first
    assert len(rig.acted("automation.pause")) == 2


def test_a_rule_on_the_outputs_own_power_does_not_answer_its_hand_switch(rig: Rig) -> None:
    rig.rules(rule(PLUG, "above", 100.0, "off", prop="power"))
    rig.report(PLUG, {"state": "ON", "power": 150.0})
    assert rig.sets() == []
    assert rig.output()["paused_until"] is not None


# ---------------------------------------------------------------- criterion 8: app command


def test_an_app_command_ends_the_pause_and_the_rule_answers(rig: Rig) -> None:
    rig.rules(rule(TH, "above", 18.0, "off"))
    rig.report(PLUG, {"state": "ON"})  # by hand: paused
    rig.report(TH, {"temperature": 20.0})
    assert rig.sets() == []
    r = rig.c.post(CMD, json={"property": "state", "value": "ON"}, headers=OP)
    assert r.status_code == 202
    out = rig.output()
    assert out["paused_until"] is None
    assert [(r["actor"], r["action"]) for r in rig.acted("automation.resume")] == [
        ("op@example.com", "automation.resume")
    ]
    assert rig.sets() == ["ON"]  # the app's; the rule waits on it
    rig.report(PLUG, {"state": "ON"})  # it applies; no pause
    assert rig.output()["paused_until"] is None
    assert rig.sets() == ["ON", "OFF"]


def test_a_failed_app_command_leaves_the_pause(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(PLUG, {"state": "ON"})
    rig.mqtt.fail = aiomqtt.MqttError("down")
    r = rig.c.post(CMD, json={"property": "state", "value": "OFF"}, headers=OP)
    assert r.status_code == 503
    assert rig.output()["paused_until"] is not None


def test_a_toggle_for_an_output_is_refused(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    r = rig.c.post(CMD, json={"property": "state", "value": "TOGGLE"}, headers=OP)
    assert r.status_code == 422 and "on or off" in r.json()["detail"]
    assert rig.mqtt.sent == []


# ---------------------------------------------------------------- criterion 9: pause end


def test_resume_works_with_device_control_off(settings: Settings) -> None:
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(PLUG, {"state": "ON"})
        assert rig.output()["paused_until"] is not None
    with started(settings, config(control=False)) as rig:
        assert rig.c.post(f"{OUTPUT}/resume", headers=OP).status_code == 204
        assert rig.output()["paused_until"] is None
        assert len(rig.acted("automation.resume")) == 1


def test_a_pause_ends_at_its_time(rig: Rig) -> None:
    rig.rules(LOWER_ON, pause_for=60)
    rig.report(PLUG, {"state": "ON"})
    rig.report(PLUG, {"state": "OFF"})
    rig.report(TH, {"temperature": 10.0})
    rig.tick(utcnow() + timedelta(seconds=30))
    assert rig.sets() == []
    rig.tick(utcnow() + timedelta(seconds=61))
    assert rig.sets() == ["ON"]
    assert rig.output()["paused_until"] is None


def test_a_pause_survives_a_restart(settings: Settings) -> None:
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(LOWER_ON)
        rig.report(PLUG, {"state": "ON"})
        until = rig.output()["paused_until"]
    with started(settings) as rig:
        assert rig.output()["paused_until"] == until


def test_resuming_without_a_pause_is_a_no_op(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    assert rig.c.post(f"{OUTPUT}/resume", headers=OP).status_code == 204
    assert rig.acted("automation.resume") == []


# ---------------------------------------------------------------- criterion 10: API


def test_a_device_with_no_outputs_lists_none(rig: Rig) -> None:
    r = rig.c.get(f"/api/v1/devices/{TH}/automation", headers=VIEWER)
    assert r.status_code == 200 and r.json() == []


def test_put_applies_defaults_and_answers_the_output(rig: Rig) -> None:
    r = rig.put(
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{k: v for k, v in LOWER_ON.items() if k != "hold"}],
            "events": [],
        }
    )
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["property"] == "state" and out["pause_for"] == 3600
    assert out["winner"] == "off" and out["fallback"] == "on"
    assert out["rules"][0]["hold"] == 0 and isinstance(out["rules"][0]["id"], int)
    assert rig.output() == out
    rows = rig.acted("automation.update")
    assert [(r["actor"], r["target"]) for r in rows] == [("admin@example.com", PLUG)]
    detail = rows[0]["detail"]
    assert detail["property"] == "state" and detail["winner"] == "off"
    assert detail["fallback"] == "on" and detail["pause_for"] == 3600
    assert detail["rules"] == [{**LOWER_ON, "hold": 0}]
    assert detail["events"] == []


def test_put_keeps_an_existing_pause(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(PLUG, {"state": "ON"})
    until = rig.output()["paused_until"]
    rig.rules(LOWER_ON, UPPER_OFF)
    assert rig.output()["paused_until"] == until


def test_put_gives_rules_new_ids_in_position_order(rig: Rig) -> None:
    first = [r["id"] for r in rig.rules(LOWER_ON, UPPER_OFF)["rules"]]
    second = rig.rules(UPPER_OFF, LOWER_ON)["rules"]
    assert not set(first) & {r["id"] for r in second}
    assert [r["sensor"] for r in second] == [OUT, TH]


def test_delete_removes_the_output(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
    assert rig.c.get(AUTO, headers=VIEWER).json() == []
    assert [r["target"] for r in rig.acted("automation.delete")] == [PLUG]


def test_a_rename_keeps_the_rules(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    devices = catalog()
    for d in devices:
        if d["id"] == PLUG:
            d["name"] = "heater_plug"
    describe(rig.c, devices)
    assert rig.output()["rules"][0]["sensor"] == TH


# ---------------------------------------------------------------- criterion 11: events


def test_status_changes_and_pauses_publish_one_event_each(rig: Rig) -> None:
    rig.report(TH, {"temperature": 10.0})
    rig.rules(rule(value=5.0))
    assert rig.events == [{"device": PLUG}]  # the save, once
    rig.rules(LOWER_ON)  # a save that changes the status too: still once
    assert rig.events == [{"device": PLUG}] * 2
    rig.report(PLUG, {"state": "ON"})  # applies Sensable's ON
    rig.report(TH, {"temperature": 15.0})  # rule -> idle
    rig.events.clear()
    rig.report(TH, {"temperature": 14.0})  # still idle
    assert rig.events == []
    rig.report(TH, {"temperature": 10.0})  # idle -> rule
    assert rig.events == [{"device": PLUG}]
    rig.events.clear()
    rig.report(PLUG, {"state": "ON", "power": 1})  # nothing changes
    assert rig.events == []
    rig.report(PLUG, {"state": "OFF"})  # by hand: a pause
    assert rig.events == [{"device": PLUG}]


# ---------------------------------------------------------------- criterion 12: refusals


@pytest.mark.parametrize("who", [VIEWER, OP])
def test_put_and_delete_need_an_admin(rig: Rig, who: dict[str, str]) -> None:
    assert (
        rig.put(
            {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": []}, who
        ).status_code
        == 403
    )
    assert rig.c.delete(OUTPUT, headers=who).status_code == 403


def test_resume_needs_an_operator(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    assert rig.c.post(f"{OUTPUT}/resume", headers=VIEWER).status_code == 403


def test_writes_need_the_csrf_header(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    bare = {"X-Test-User": "admin@example.com"}
    body = {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": []}
    assert rig.c.put(OUTPUT, json=body, headers=bare).status_code == 403
    assert rig.c.delete(OUTPUT, headers=bare).status_code == 403
    assert rig.c.post(f"{OUTPUT}/resume", headers=bare).status_code == 403


def test_requests_need_an_identity(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    assert rig.c.get(AUTO, headers=H).status_code == 401
    assert rig.c.put(OUTPUT, json={}, headers=H).status_code == 401
    assert rig.c.delete(OUTPUT, headers=H).status_code == 401
    assert rig.c.post(f"{OUTPUT}/resume", headers=H).status_code == 401


@pytest.mark.parametrize(
    "body",
    [
        {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": [], "extra": 1},
        {"fallback": "on", "rules": [LOWER_ON], "events": []},
        {"winner": "off", "fallback": "on", "rules": [{**LOWER_ON, "extra": 1}], "events": []},
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{k: v for k, v in LOWER_ON.items() if k != "sensor"}],
            "events": [],
        },
        {"winner": "maybe", "fallback": "on", "rules": [LOWER_ON], "events": []},
        {"winner": "off", "fallback": "ON", "rules": [LOWER_ON], "events": []},
        {"winner": "off", "fallback": "on", "rules": [{**LOWER_ON, "set": "toggle"}], "events": []},
        {"winner": "off", "fallback": "on", "rules": [{**LOWER_ON, "op": "equals"}], "events": []},
        {"winner": "off", "fallback": "on", "rules": [{**LOWER_ON, "hold": -1}], "events": []},
        {"winner": "off", "fallback": "on", "rules": [{**LOWER_ON, "hold": 86401}], "events": []},
        {"winner": "off", "fallback": "on", "pause_for": 59, "rules": [LOWER_ON], "events": []},
        {"winner": "off", "fallback": "on", "pause_for": 86401, "rules": [LOWER_ON], "events": []},
        {"winner": "off", "fallback": "on", "rules": [], "events": []},
        {"winner": "off", "fallback": "on", "rules": [LOWER_ON] * 21, "events": []},
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{**LOWER_ON, "sensor": "0xnothere"}],
            "events": [],
        },
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{**LOWER_ON, "property": "state", "sensor": PLUG}],
            "events": [],
        },
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{**LOWER_ON, "property": "nothing"}],
            "events": [],
        },
        {"winner": "off", "fallback": "on", "rules": [LOWER_ON]},
    ],
    ids=[
        "unknown-field",
        "missing-winner",
        "unknown-rule-field",
        "missing-sensor",
        "bad-winner",
        "bad-fallback",
        "bad-set",
        "bad-op",
        "hold-below-0",
        "hold-over-a-day",
        "pause-under-a-minute",
        "pause-over-a-day",
        "no-rules-and-no-events",
        "21-rules",
        "unknown-sensor",
        "sensor-property-not-numeric",
        "sensor-property-unknown",
        "missing-events",
    ],
)
def test_put_refuses_a_bad_body(rig: Rig, body: dict[str, Any]) -> None:
    assert rig.put(body).status_code == 422
    assert rig.acted("automation.update") == []


def test_put_refuses_a_value_that_is_not_finite(rig: Rig) -> None:
    body = json.dumps(
        {
            "winner": "off",
            "fallback": "on",
            "rules": [{**LOWER_ON, "value": float("nan")}],
            "events": [],
        }
    )
    assert "NaN" in body
    r = rig.c.put(OUTPUT, content=body, headers={**ADMIN, "Content-Type": "application/json"})
    assert r.status_code == 422


def test_put_refuses_a_removed_sensor(rig: Rig) -> None:
    rig.report(OUT, {"temperature": 1.0})
    describe(rig.c, catalog(without=OUT))
    assert (
        rig.put({"winner": "off", "fallback": "on", "rules": [UPPER_OFF], "events": []}).status_code
        == 422
    )


@pytest.mark.parametrize(
    "prop", ["power", "power_on_behavior", "child_lock", "overload", "pulse", "nothing"], ids=str
)
def test_put_refuses_a_property_that_cannot_be_an_output(rig: Rig, prop: str) -> None:
    body = {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": []}
    assert rig.c.put(f"{AUTO}/{prop}", json=body, headers=ADMIN).status_code == 422


def test_resume_and_delete_refuse_a_property_that_is_not_an_output(rig: Rig) -> None:
    assert rig.c.post(f"{OUTPUT}/resume", headers=OP).status_code == 404
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 404


def test_an_unknown_device_is_404(rig: Rig) -> None:
    assert rig.c.get("/api/v1/devices/0xnothere/automation", headers=VIEWER).status_code == 404
    gone = "/api/v1/devices/0xnothere/automation/state"
    assert rig.c.post(f"{gone}/resume", headers=OP).status_code == 404
    assert rig.c.delete(gone, headers=ADMIN).status_code == 404
    body = {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": []}
    assert (
        rig.c.put(
            "/api/v1/devices/0xnothere/automation/state", json=body, headers=ADMIN
        ).status_code
        == 404
    )


# ---------------------------------------------------------------- races and failed writes


def gate_sends(rig: Rig) -> asyncio.Event:
    """Holds each send after its `automation.set` row is written, until the event is set."""
    gate: asyncio.Event = rig.c.portal.call(asyncio.Event)
    audit = rig.svc.storage.audit

    async def gated(
        actor: str, action: str, target: str | None, detail: dict[str, Any] | None = None
    ) -> None:
        await audit(actor, action, target, detail)
        if action == "automation.set":
            await gate.wait()

    rig.svc.storage.audit = gated
    return gate


def held_report(rig: Rig, dev: str, payload: dict[str, Any]) -> Any:
    topic, raw = message(dev, payload)
    task = rig.c.portal.start_task_soon(rig.svc.transports.handle, topic, raw, utcnow())
    rig.c.portal.call(asyncio.sleep, 0.05)  # the send now waits after its audit
    return task


def test_a_hand_switch_after_the_audit_stops_the_send(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    gate = gate_sends(rig)
    task = held_report(rig, TH, {"temperature": 10.0})
    rig.report(PLUG, {"state": "ON"})  # by hand, before Sensable's ON is published
    rig.c.portal.call(gate.set)
    task.result(5)
    assert rig.sets() == []
    assert len(rig.acted("automation.set")) == 1
    assert rig.output()["paused_until"] is not None


def test_an_output_deleted_during_a_send_is_sent_nothing(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    gate = gate_sends(rig)
    task = held_report(rig, TH, {"temperature": 10.0})
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
    rig.c.portal.call(gate.set)
    task.result(5)
    assert rig.sets() == []


def test_an_evaluation_after_the_delete_writes_nothing(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    out = rig.svc.automations.outputs[(PLUG, "state")]  # as a tick holds it
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
    rig.report(TH, {"temperature": 10.0})
    rig.c.portal.call(rig.svc.automations.evaluate, out, utcnow())
    assert rig.acted("automation.set") == []
    assert rig.sets() == []


def test_a_change_during_an_evaluation_is_evaluated_after_it(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    gate = gate_sends(rig)
    task = held_report(rig, TH, {"temperature": 10.0})
    rig.report(TH, {"temperature": 15.0})  # no rule holds now; its evaluation waits
    rig.c.portal.call(gate.set)
    task.result(5)
    assert rig.sets() == ["ON"]
    assert rig.output()["status"]["reason"] == "idle"


def test_a_pause_whose_write_fails_is_written_at_the_next_tick(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    write = rig.svc.storage.set_automation_pause

    async def broken(*args: Any) -> None:
        raise RuntimeError("database gone")

    rig.svc.storage.set_automation_pause = broken
    with pytest.raises(RuntimeError):
        rig.report(PLUG, {"state": "ON"})
    rig.svc.storage.set_automation_pause = write
    assert rig.acted("automation.pause") == []
    rig.tick(utcnow())
    assert len(rig.acted("automation.pause")) == 1


def test_a_resume_whose_write_fails_leaves_the_pause(rig: Rig) -> None:
    rig.rules(LOWER_ON)
    rig.report(PLUG, {"state": "ON"})
    write = rig.svc.storage.set_automation_pause

    async def broken(*args: Any) -> None:
        raise RuntimeError("database gone")

    rig.svc.storage.set_automation_pause = broken
    with pytest.raises(RuntimeError):
        rig.c.post(f"{OUTPUT}/resume", headers=OP)
    rig.svc.storage.set_automation_pause = write
    assert rig.output()["paused_until"] is not None


def test_a_rule_on_a_derived_property_acts(rig: Rig) -> None:
    rig.rules(rule(prop="dew_point", value=5.0))
    rig.report(TH, {"temperature": 10.0, "humidity": 40.0})  # dew point about -3 °C
    assert rig.sets() == ["ON"]


def test_a_sensor_back_from_stale_acts_only_on_its_next_report(rig: Rig) -> None:
    t0 = utcnow()
    rig.report(PLUG, {"state": "ON"}, t0)
    rig.rules(rule(TH, "above", 18.0, "off"), fallback="on")
    rig.report(TH, {"temperature": 15.0}, t0)
    rig.tick(t0 + timedelta(minutes=31))  # stale: at its fallback, already on
    assert rig.output()["status"]["reason"] == "fallback"
    rig.report(TH, {"temperature": 20.0}, t0 + timedelta(minutes=32))
    assert rig.sets() == ["OFF"]


# ================================================================ scheduled events
# docs/specs/scheduled-events.md. The site's zone is America/Chicago (`site_config`).
CHI = ZoneInfo("America/Chicago")
SITE = "/api/v1/site/settings"


def ends_quickly(rig: Rig) -> None:
    """A tracked command ends `not_confirmed` after one send, within a fraction of a second."""
    rig.svc.commands.resend_after = 0.05
    rig.svc.commands.max_sends = 1


def settle(rig: Rig) -> None:
    rig.c.portal.call(asyncio.sleep, 0.2)


def minute(t: datetime) -> datetime:
    return t.replace(second=0, microsecond=0)


def hhmm(t: datetime) -> str:
    return t.astimezone(CHI).strftime("%H:%M")


def ev(
    set: str = "on",
    at: datetime | None = None,
    sun: str | None = None,
    offset: int | None = None,
    days: list[str] | None = None,
) -> dict[str, Any]:
    """An event at ``at``'s local minute, or at ``sun``."""
    e: dict[str, Any] = {"set": set, "at": sun or "time"}
    if sun is None:
        assert at is not None
        e["time"] = hhmm(at)
    if offset is not None:
        e["offset"] = offset
    if days is not None:
        e["days"] = days
    return e


class Clock:
    def __init__(self, t: datetime) -> None:
        self.t = t


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """The engine's own `utcnow` (saves, startup), set by the test; ticks take their time."""
    c = Clock(minute(utcnow()) + timedelta(minutes=1))
    monkeypatch.setattr("sensable.automations.utcnow", lambda: c.t)
    return c


def when(iso: str) -> datetime:
    return datetime.fromisoformat(iso)


def occurrence(o: dict[str, Any] | None) -> tuple[str, datetime] | None:
    """An answered `scheduled` or `next`, its instant parsed."""
    return None if o is None else (o["value"], when(o["at"]))


def scheduled(rig: Rig) -> Any:
    return rig.output()["scheduled"]


def stored_scheduled(rig: Rig) -> Any:
    async def row() -> Any:
        outs, _ = await rig.svc.storage.load_automations()
        o = next(o for o in outs if o["device_id"] == PLUG and o["property"] == "state")
        return o["scheduled"], o["scheduled_at"]

    return rig.c.portal.call(row)


def move_site(rig: Rig) -> None:
    assert rig.c.post("/api/v1/site/import", headers=ADMIN).status_code == 200


# ---------------------------------------------------------------- criterion 3: taking


def test_a_tick_at_an_occurrence_sets_the_scheduled_value_once(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=2)
    rig.rules(events=(ev("on", at),))
    rig.tick(at - timedelta(seconds=1))
    assert scheduled(rig) is None and rig.sets() == []
    rig.tick(at + timedelta(seconds=5))
    assert occurrence(scheduled(rig)) == ("on", at)
    assert stored_scheduled(rig)[0] == "on"
    rows = rig.acted("automation.event")
    assert [(r["actor"], r["target"]) for r in rows] == [("sensable", PLUG)]
    assert rows[0]["detail"] == {
        "property": "state",
        "value": "on",
        "at": at.isoformat(),
        "ended_pause": False,
    }
    assert rig.sets() == ["ON"]
    rig.tick(at + timedelta(seconds=35))
    assert len(rig.acted("automation.event")) == 1


def test_a_report_takes_no_occurrence(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=2)
    rig.rules(events=(ev("on", at),))
    rig.report(PLUG, {"state": "OFF", "power": 0}, at + timedelta(seconds=1))
    rig.report(TH, {"temperature": 20.0}, at + timedelta(seconds=2))
    assert scheduled(rig) is None and rig.acted("automation.event") == []
    rig.tick(at + timedelta(seconds=3))
    assert scheduled(rig) is not None


def test_a_save_takes_what_was_due_then_nothing_already_past(rig: Rig, clock: Clock) -> None:
    t0 = clock.t
    rig.rules(events=(ev("on", t0 + timedelta(minutes=1)),))
    clock.t = t0 + timedelta(minutes=2)  # the occurrence is due; no tick has taken it
    rig.rules(events=(ev("off", t0 + timedelta(minutes=1)), ev("on", t0 + timedelta(minutes=10))))
    assert occurrence(scheduled(rig)) == ("on", (t0 + timedelta(minutes=1)))
    rig.tick(t0 + timedelta(minutes=3))  # the new "off" at t0+1 is already past
    assert scheduled(rig)["value"] == "on"
    assert [r["detail"]["value"] for r in rig.acted("automation.event")] == ["on"]


def test_a_basis_change_by_patch_takes_nothing_already_past(rig: Rig, clock: Clock) -> None:
    t0 = clock.t
    move_site(rig)
    utc_time = (t0 + timedelta(minutes=1)).astimezone(UTC).strftime("%H:%M")
    rig.rules(events=({"set": "on", "at": "time", "time": utc_time},))
    clock.t = t0 + timedelta(minutes=3)
    r = rig.c.patch(SITE, json={"site": {"timezone": "UTC"}}, headers=ADMIN)
    assert r.status_code == 200, r.text
    rig.tick(t0 + timedelta(minutes=4))  # the occurrence at t0+1 in UTC is past
    assert scheduled(rig) is None


def test_a_basis_change_in_the_file_takes_nothing_already_past(
    settings: Settings, clock: Clock
) -> None:
    t0 = clock.t
    utc_time = (t0 + timedelta(minutes=1)).astimezone(UTC).strftime("%H:%M")
    with started(settings) as rig:
        rig.rules(events=({"set": "on", "at": "time", "time": utc_time},))
    clock.t = t0 + timedelta(minutes=3)
    cfg = config()
    cfg.site.timezone = "UTC"
    with started(settings, cfg) as rig:
        rig.tick(t0 + timedelta(minutes=4))
        assert scheduled(rig) is None
        assert rig.acted("automation.event") == []


def test_the_first_start_after_the_upgrade_takes_nothing_already_past(
    settings: Settings, clock: Clock
) -> None:
    """An install upgraded to 0021: no stored basis and no `events_through`. The first start
    stores both and takes nothing before it (Behavior 3)."""
    t0 = clock.t
    with started(settings) as rig:
        rig.rules(events=(ev("on", t0 + timedelta(minutes=1)),))

        async def as_upgraded() -> None:
            async with rig.svc.storage.engine.begin() as conn:
                await conn.execute(update(automation_outputs).values(events_through=None))
                await conn.execute(delete(kv).where(kv.c.key == "schedule.basis"))

        rig.c.portal.call(as_upgraded)
    clock.t = t0 + timedelta(minutes=3)
    with started(settings) as rig:

        async def stored() -> tuple[Any, Any]:
            async with rig.svc.storage.engine.connect() as conn:
                through = await conn.scalar(select(automation_outputs.c.events_through))
                basis = await conn.scalar(select(kv.c.value).where(kv.c.key == "schedule.basis"))
                return through, basis

        through, basis = rig.c.portal.call(stored)
        assert through is not None and basis is not None
        assert scheduled(rig) is None
        assert rig.acted("automation.event") == []


def test_a_new_wanted_value_while_the_device_is_quiet_clears_trying_since(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    rig.rules(LOWER_ON, fallback="off")
    rig.report(TH, {"temperature": 10.0}, t0)
    assert rig.sets() == ["ON"]  # on, not followed
    settle(rig)
    rig.avail(PLUG, "offline", t0 + timedelta(seconds=5))
    rig.avail(TH, "offline", t0 + timedelta(seconds=6))  # wanted: the fallback, off
    status = rig.output()["status"]
    assert (status["reason"], status["value"]) == ("fallback", "off")
    assert (status["trying_since"], status["tries"]) == (None, 0)


def test_after_a_restart_only_the_latest_missed_occurrence_acts(
    settings: Settings, clock: Clock
) -> None:
    t0 = clock.t
    with started(settings) as rig:
        rig.report(PLUG, {"state": "ON"})
        rig.rules(
            events=(ev("on", t0 + timedelta(minutes=1)), ev("off", t0 + timedelta(minutes=2)))
        )
    clock.t = t0 + timedelta(minutes=5)
    with started(settings) as rig:
        assert occurrence(scheduled(rig)) == ("off", (t0 + timedelta(minutes=2)))
        assert [r["detail"]["value"] for r in rig.acted("automation.event")] == ["off"]


def test_with_control_off_nothing_is_taken_then_or_later(settings: Settings, clock: Clock) -> None:
    t0 = clock.t
    at = t0 + timedelta(minutes=1)
    with started(settings, config(control=False)) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.rules(events=(ev("on", at),))
        rig.tick(at + timedelta(seconds=5))
        assert scheduled(rig) is None and rig.acted("automation.event") == []
        assert rig.output()["next"] is not None
    clock.t = at + timedelta(minutes=1)
    with started(settings) as rig:
        rig.tick(at + timedelta(minutes=1, seconds=30))
        assert scheduled(rig) is None and rig.acted("automation.event") == []


# ---------------------------------------------------------------- criterion 4: wanted, drops


def test_a_scheduled_value_is_sent_when_no_rule_holds(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    rig.tick(at)
    assert rig.sets() == ["ON"]
    assert rig.acted("automation.set")[0]["detail"]["reason"] == "event"
    assert rig.output()["status"]["reason"] == "event"
    assert rig.output()["status"]["value"] == "on"


def test_a_holding_rule_comes_first_and_the_event_follows_it(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.report(OUT, {"temperature": 20.0})
    rig.rules(UPPER_OFF, events=(ev("on", at),))
    rig.tick(at)
    assert scheduled(rig)["value"] == "on"
    assert rig.output()["status"]["reason"] == "rule" and rig.sets() == []
    rig.report(OUT, {"temperature": 15.0})
    assert rig.output()["status"]["reason"] == "event"
    assert rig.sets() == ["ON"]


def test_the_fallback_comes_before_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(rule(OUT, "above", 18.3, "on"), events=(ev("off", at),), fallback="on")
    rig.report(PLUG, {"state": "ON"})
    rig.avail(OUT, "offline")
    rig.tick(at)
    assert rig.output()["status"]["reason"] == "fallback"
    assert rig.sets() == []


def test_a_scheduled_value_the_device_has_under_a_rule_is_dropped(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(LOWER_ON, events=(ev("on", at),))
    rig.report(TH, {"temperature": 10.0})
    rig.report(PLUG, {"state": "ON"})  # applies the rule's ON
    rig.tick(at)
    assert scheduled(rig) is None and stored_scheduled(rig)[0] is None
    rig.report(TH, {"temperature": 15.0})
    assert rig.output()["status"]["reason"] == "idle"


def test_an_occurrence_ends_a_hand_switchs_pause(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("off", at),))
    rig.report(PLUG, {"state": "ON"})  # by hand
    assert rig.output()["paused_until"] is not None
    rig.tick(at)
    assert rig.output()["paused_until"] is None
    assert rig.acted("automation.event")[0]["detail"]["ended_pause"] is True
    assert rig.sets() == ["OFF"]


def test_the_device_following_drops_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    rig.tick(at)
    rig.report(PLUG, {"state": "ON"})
    assert scheduled(rig) is None and stored_scheduled(rig)[0] is None
    assert rig.output()["status"]["reason"] == "idle"


def test_a_hand_switch_drops_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.report(OUT, {"temperature": 20.0})
    rig.rules(UPPER_OFF, events=(ev("on", at),))  # the rule holds off over the event's on
    rig.tick(at)
    assert scheduled(rig)["value"] == "on"
    rig.report(PLUG, {"state": "ON"})  # by hand
    assert rig.output()["paused_until"] is not None
    assert scheduled(rig) is None and stored_scheduled(rig)[0] is None


def test_an_app_command_drops_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    rig.mqtt.fail = aiomqtt.MqttError("down")  # the scheduled ON is not delivered
    rig.tick(at)
    rig.mqtt.fail = None
    r = rig.c.post(CMD, json={"property": "state", "value": "OFF"}, headers=OP)
    assert r.status_code == 202, r.text
    assert scheduled(rig) is None and stored_scheduled(rig)[0] is None


def test_the_next_occurrence_replaces_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    t0 = clock.t
    rig.mqtt.fail = aiomqtt.MqttError("down")  # the plug stays off, not following
    rig.rules(events=(ev("on", t0 + timedelta(minutes=1)), ev("on", t0 + timedelta(minutes=2))))
    rig.tick(t0 + timedelta(minutes=1))
    assert occurrence(scheduled(rig)) == ("on", t0 + timedelta(minutes=1))
    rig.tick(t0 + timedelta(minutes=2))
    assert occurrence(scheduled(rig)) == ("on", t0 + timedelta(minutes=2))
    assert stored_scheduled(rig) == ("on", t0 + timedelta(minutes=2))


@pytest.mark.parametrize("how", ["no-events", "delete", "control-off"])
def test_a_save_without_events_a_delete_or_control_off_drops_it(
    settings: Settings, clock: Clock, how: str
) -> None:
    at = clock.t + timedelta(minutes=1)
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.mqtt.fail = aiomqtt.MqttError("down")
        rig.rules(LOWER_ON, events=(ev("on", at),))
        rig.tick(at)
        assert scheduled(rig) is not None
        if how == "no-events":
            rig.rules(LOWER_ON)
            assert scheduled(rig) is None and stored_scheduled(rig)[0] is None
        elif how == "delete":
            assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
            rig.rules(LOWER_ON)
            assert scheduled(rig) is None
    if how == "control-off":
        with started(settings, config(control=False)) as rig:
            rig.tick(at + timedelta(seconds=30))
    with started(settings) as rig:
        assert scheduled(rig) is None and stored_scheduled(rig)[0] is None


def test_a_failed_drop_write_is_retried_at_the_next_tick(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    rig.tick(at)
    write = rig.svc.storage.set_automation_scheduled

    async def broken(*args: Any) -> None:
        raise RuntimeError("database gone")

    rig.svc.storage.set_automation_scheduled = broken
    with pytest.raises(RuntimeError):
        rig.report(PLUG, {"state": "ON"})
    rig.svc.storage.set_automation_scheduled = write
    assert scheduled(rig) is None and stored_scheduled(rig)[0] == "on"
    rig.tick(at + timedelta(seconds=30))
    assert stored_scheduled(rig)[0] is None


def test_a_save_keeping_events_keeps_the_scheduled_value(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.mqtt.fail = aiomqtt.MqttError("down")
    rig.rules(events=(ev("on", at),))
    rig.tick(at)
    rig.rules(LOWER_ON, events=(ev("on", at),))
    assert scheduled(rig)["value"] == "on"


def test_a_scheduled_value_not_dropped_is_wanted_after_a_restart(
    settings: Settings, clock: Clock
) -> None:
    at = clock.t + timedelta(minutes=1)
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        rig.mqtt.fail = aiomqtt.MqttError("down")
        rig.rules(events=(ev("on", at),))
        rig.tick(at)
    with started(settings) as rig:
        assert scheduled(rig)["value"] == "on"
        rig.report(PLUG, {"state": "OFF"})
        rig.tick(at + timedelta(minutes=1))
        assert rig.sets() == ["ON"]


def test_a_device_back_at_the_other_value_is_sent_the_scheduled_value(
    rig: Rig, clock: Clock
) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.report(PLUG, {"state": "ON"})
    rig.rules(events=(ev("on", at),))
    rig.avail(PLUG, "offline")
    rig.tick(at)  # quiet with ON stored: not dropped
    assert scheduled(rig)["value"] == "on"
    rig.avail(PLUG, "online", at + timedelta(minutes=1))
    rig.report(PLUG, {"state": "OFF"}, at + timedelta(minutes=1))  # back, at the other value
    assert rig.output()["paused_until"] is None
    assert rig.sets() == ["ON"]


# ---------------------------------------------------------------- criterion 5: tries (#193)


def tried(rig: Rig, t0: datetime) -> None:
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0}, t0)
    assert rig.sets() == ["ON"]
    settle(rig)


def test_tries_back_off_whatever_the_device_reports(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    t = t0
    for n, wait in enumerate((1, 2, 4, 8, 16, 30, 30), start=2):
        rig.report(PLUG, {"state": "OFF", "power": 0}, t + timedelta(minutes=wait, seconds=-5))
        rig.report(TH, {"temperature": 10.0}, t + timedelta(minutes=wait, seconds=-4))
        rig.tick(t + timedelta(minutes=wait, seconds=-1))
        assert len(rig.sets()) == n - 1, (n, wait)
        t = t + timedelta(minutes=wait)
        rig.tick(t)
        assert len(rig.sets()) == n, (n, wait)
        settle(rig)
    assert len(rig.acted("automation.set")) == 8


def test_a_silent_device_is_tried_on_the_same_back_off(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.tick(t0 + timedelta(seconds=59))
    assert len(rig.sets()) == 1
    rig.tick(t0 + timedelta(minutes=1))
    assert len(rig.sets()) == 2
    settle(rig)
    rig.tick(t0 + timedelta(minutes=2, seconds=59))
    assert len(rig.sets()) == 2
    rig.tick(t0 + timedelta(minutes=3))
    assert len(rig.sets()) == 3


def test_the_wanted_value_flapping_through_none_brings_no_try_sooner(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.report(TH, {"temperature": 15.0}, t0 + timedelta(seconds=10))
    rig.report(TH, {"temperature": 10.0}, t0 + timedelta(seconds=20))
    assert len(rig.sets()) == 1
    rig.tick(t0 + timedelta(minutes=1))
    assert len(rig.sets()) == 2


def test_following_since_the_last_try_makes_the_next_try_start_at_once(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.report(PLUG, {"state": "ON"}, t0 + timedelta(seconds=5))  # follows, late
    rig.report(PLUG, {"state": "OFF"}, t0 + timedelta(seconds=10))  # by hand: a pause
    rig.c.post(f"{OUTPUT}/resume", headers=OP)
    assert len(rig.sets()) == 2


def test_the_first_report_after_quiet_makes_the_next_try_start_at_once(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.avail(PLUG, "offline", t0 + timedelta(seconds=5))
    rig.avail(PLUG, "online", t0 + timedelta(seconds=9))
    rig.report(PLUG, {"state": "OFF"}, t0 + timedelta(seconds=10))
    assert len(rig.sets()) == 2


def test_a_save_makes_the_next_try_start_at_once(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.rules(LOWER_ON)
    assert len(rig.sets()) == 2


def test_startup_makes_the_next_try_start_at_once(settings: Settings) -> None:
    with started(settings) as rig:
        rig.report(PLUG, {"state": "OFF"})
        ends_quickly(rig)
        tried(rig, utcnow())
    with started(settings) as rig:
        rig.report(TH, {"temperature": 10.0})
        rig.tick(utcnow())
        assert rig.sets() == ["ON"]


def test_a_pending_command_delays_a_try(rig: Rig) -> None:
    t0 = utcnow()
    rig.rules(LOWER_ON)
    rig.report(TH, {"temperature": 10.0}, t0)  # its command stays pending (resend_after 1h)
    rig.tick(t0 + timedelta(minutes=5))
    assert rig.sets() == ["ON"]


def test_trying_since_and_tries_are_answered_and_cleared(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    status = rig.output()["status"]
    assert (when(status["trying_since"]), status["tries"]) == (t0, 1)
    rig.avail(PLUG, "offline", t0 + timedelta(seconds=5))
    assert rig.output()["status"]["tries"] == 1  # still not following while quiet
    rig.avail(PLUG, "online", t0 + timedelta(seconds=9))
    rig.report(PLUG, {"state": "OFF"}, t0 + timedelta(seconds=10))
    status = rig.output()["status"]
    assert (when(status["trying_since"]), status["tries"]) == (t0, 2)
    rig.report(PLUG, {"state": "ON"}, t0 + timedelta(seconds=20))
    status = rig.output()["status"]
    assert (status["trying_since"], status["tries"]) == (None, 0)


def test_a_new_wanted_value_clears_trying_since(rig: Rig) -> None:
    ends_quickly(rig)
    t0 = utcnow()
    tried(rig, t0)
    rig.report(TH, {"temperature": 15.0}, t0 + timedelta(seconds=10))  # wanted: none
    status = rig.output()["status"]
    assert (status["trying_since"], status["tries"]) == (None, 0)


# ---------------------------------------------------------------- criterion 6: publishing


def test_a_scheduled_value_and_a_try_publish_one_event_each(rig: Rig, clock: Clock) -> None:
    ends_quickly(rig)
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    rig.events.clear()
    rig.tick(at)  # the scheduled value, its status and the first try: one event
    assert rig.events == [{"device": PLUG}]
    settle(rig)
    rig.events.clear()
    rig.tick(at + timedelta(seconds=30))  # nothing changes
    assert rig.events == []
    rig.tick(at + timedelta(minutes=1))  # a second try: tries changes
    assert rig.events == [{"device": PLUG}]


def test_a_basis_change_publishes_the_new_next(rig: Rig, clock: Clock) -> None:
    move_site(rig)
    rig.rules(events=(ev("on", clock.t + timedelta(hours=2)),))
    before = rig.output()["next"]
    rig.events.clear()
    r = rig.c.patch(SITE, json={"site": {"timezone": "Asia/Tokyo"}}, headers=ADMIN)
    assert r.status_code == 200, r.text
    assert {"device": PLUG} in rig.events
    assert rig.output()["next"] != before


# ---------------------------------------------------------------- criterion 7: API


def test_an_output_with_only_events_is_saved_and_answered(rig: Rig, clock: Clock) -> None:
    at = clock.t + timedelta(minutes=30)
    out = rig.rules(events=(ev("on", at), ev("off", sun="sunset", offset=-15, days=["sat"])))
    assert out["rules"] == []
    first, second = out["events"]
    assert isinstance(first["id"], int)
    assert {k: v for k, v in first.items() if k != "id"} == {
        "set": "on",
        "at": "time",
        "time": hhmm(at),
        "offset": 0,
        "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
    }
    assert {k: v for k, v in second.items() if k != "id"} == {
        "set": "off",
        "at": "sunset",
        "time": None,
        "offset": -15,
        "days": ["sat"],
    }
    assert out["scheduled"] is None
    assert occurrence(out["next"]) == ("on", at)
    assert rig.output() == out


def test_each_save_gives_events_new_ids_in_position_order(rig: Rig, clock: Clock) -> None:
    a, b = ev("on", clock.t + timedelta(hours=1)), ev("off", clock.t + timedelta(hours=2))
    first = [e["id"] for e in rig.rules(events=(a, b))["events"]]
    second = rig.rules(events=(b, a))["events"]
    assert not set(first) & {e["id"] for e in second}
    assert [e["set"] for e in second] == ["off", "on"]


def test_an_event_read_from_get_saves_unchanged(rig: Rig, clock: Clock) -> None:
    out = rig.rules(events=(ev("on", clock.t + timedelta(hours=1)), ev("off", sun="sunrise")))
    events = [{k: v for k, v in e.items() if k != "id"} for e in out["events"]]
    again = rig.rules(events=tuple(events))
    assert [{k: v for k, v in e.items() if k != "id"} for e in again["events"]] == events


def test_delete_removes_the_events(rig: Rig, clock: Clock) -> None:
    rig.rules(events=(ev("on", clock.t + timedelta(hours=1)),))
    assert rig.c.delete(OUTPUT, headers=ADMIN).status_code == 204
    assert rig.rules(LOWER_ON)["events"] == []


def test_a_sun_event_without_a_location_saves_and_has_no_next(rig: Rig) -> None:
    out = rig.rules(events=(ev("on", sun="sunset"),))
    assert out["next"] is None


# ---------------------------------------------------------------- criterion 9: containment


def test_an_output_whose_evaluation_raises_does_not_stop_the_others(
    rig: Rig, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    at = clock.t + timedelta(minutes=1)
    rig.rules(events=(ev("on", at),))
    engine = rig.svc.automations
    real = engine._evaluate
    ghost = copy.copy(engine.outputs[(PLUG, "state")])
    ghost.device = "0xghost"

    async def flaky(out: Any, now: datetime) -> None:
        if out.device == "0xghost":
            raise RuntimeError("bad event")
        await real(out, now)

    monkeypatch.setattr(engine, "_evaluate", flaky)
    engine.outputs = {("0xghost", "state"): ghost, **engine.outputs}
    rig.tick(at)
    assert rig.sets() == ["ON"]


# ---------------------------------------------------------------- criterion 10: refusals


@pytest.mark.parametrize("who", [VIEWER, OP])
def test_putting_events_needs_an_admin(rig: Rig, clock: Clock, who: dict[str, str]) -> None:
    body = {"winner": "off", "fallback": "on", "rules": [], "events": [ev("on", clock.t)]}
    assert rig.put(body, who).status_code == 403
    assert rig.acted("automation.update") == []


GOOD = {"set": "on", "at": "time", "time": "19:00"}


@pytest.mark.parametrize(
    "events",
    [
        [GOOD] * 21,
        [{**GOOD, "time": "7pm"}],
        [{**GOOD, "time": "24:00"}],
        [{**GOOD, "time": "19:60"}],
        [{**GOOD, "time": "9:00"}],
        [{**GOOD, "time": 1900}],
        [{"set": "on", "at": "sunset", "time": "19:00"}],
        [{"set": "on", "at": "time"}],
        [{"set": "on", "at": "time", "time": None}],
        [{**GOOD, "set": "toggle"}],
        [{**GOOD, "set": "ON"}],
        [{**GOOD, "at": "noon"}],
        [{**GOOD, "extra": 1}],
        [{"set": "on", "at": "sunset", "offset": 181}],
        [{"set": "on", "at": "sunset", "offset": -181}],
        [{"set": "on", "at": "sunset", "offset": 1.5}],
        [{"set": "on", "at": "sunset", "offset": "10"}],
        [{"set": "on", "at": "sunset", "offset": True}],
        [{**GOOD, "offset": 5}],
        [{**GOOD, "days": "mon"}],
        [{**GOOD, "days": []}],
        [{**GOOD, "days": ["monday"]}],
        [{**GOOD, "days": ["mon", "mon"]}],
        "on at 7",
        None,
    ],
    ids=[
        "21-events",
        "time-not-hh-mm",
        "time-24",
        "time-minute-60",
        "time-one-digit-hour",
        "time-a-number",
        "time-on-a-sun-event",
        "time-missing",
        "time-null-on-a-time-event",
        "set-toggle",
        "set-upper-case",
        "at-unknown",
        "unknown-field",
        "offset-over-180",
        "offset-under-180",
        "offset-not-an-integer",
        "offset-a-string",
        "offset-a-boolean",
        "offset-on-a-time-event",
        "days-not-a-list",
        "days-empty",
        "days-unknown",
        "days-repeated",
        "events-not-a-list",
        "events-null",
    ],
)
def test_put_refuses_bad_events(rig: Rig, events: Any) -> None:
    body = {"winner": "off", "fallback": "on", "rules": [LOWER_ON], "events": events}
    assert rig.put(body).status_code == 422
    assert rig.acted("automation.update") == []


def test_a_null_time_on_a_sun_event_is_accepted(rig: Rig) -> None:
    out = rig.rules(events=({"set": "on", "at": "sunset", "time": None},))
    assert out["events"][0]["time"] is None
