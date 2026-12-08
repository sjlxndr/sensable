# SPDX-License-Identifier: Apache-2.0
"""Device commands tracked until applied (docs/specs/command-tracking.md)."""

from __future__ import annotations

import asyncio
import copy
import json
import time
from collections.abc import Callable, Iterator
from typing import Any

import aiomqtt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from sensable.api.app import create_app
from sensable.config import Settings
from sensable.storage.tables import audit_log

from .conftest import HeaderVerifier, site_config
from .transports import DEVICES, ID, TRANSPORTS, listed, report, send

T = "bench"
H = {"X-Requested-With": "sensable"}
PLUG = ID["greenhouse_plug"]
OP = {**H, "X-Test-User": "op@example.com"}
VIEWER = {"X-Test-User": "viewer@example.com"}
CMD = f"/api/v1/devices/{PLUG}/commands"


def catalog() -> list[dict[str, Any]]:
    """The test site's devices, with the plug's `led_brightness` uncategorized: a writable number
    that is not a remote setting, so the commands route still takes it
    (docs/specs/remote-settings.md)."""
    entries = copy.deepcopy(DEVICES)
    for d in entries:
        if d["id"] == PLUG:
            del d["specs"]["led_brightness"]["category"]
    return entries


def describe(c: TestClient, entries: list[dict[str, Any]]) -> None:
    """Describe each entry and list exactly those, as the transport's device list would."""
    for d in entries:
        send(c, f"{T}/seen", d)
    listed(c, [d["id"] for d in entries])


def audits(c: TestClient) -> list[dict[str, Any]]:
    svc = c.app.state.svc  # type: ignore[attr-defined]

    async def rows() -> list[dict[str, Any]]:
        async with svc.storage.engine.connect() as conn:
            res = await conn.execute(select(audit_log).order_by(audit_log.c.id))
            return [dict(r._mapping) for r in res]

    return c.portal.call(rows)


class FakeClient:
    """Stands in for aiomqtt's client: records each publish, or raises when told to."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []
        self.fail: Exception | None = None

    async def publish(self, topic: str, payload: str, qos: int = 0) -> None:
        if self.fail is not None:
            raise self.fail
        self.sent.append((topic, json.loads(payload)))

    def sets(self) -> list[tuple[str, dict[str, Any]]]:
        return [(t, p) for t, p in self.sent if t.endswith("/set")]


class Stack:
    def __init__(self, c: TestClient) -> None:
        self.c = c
        self.svc: Any = c.app.state.svc  # type: ignore[attr-defined]
        self.mqtt = FakeClient()
        self.svc.transports.connection("bench").client = self.mqtt
        self.events: list[dict[str, Any]] = []
        publish = self.svc.bus.publish

        def spy(event: str, data: dict[str, Any]) -> None:
            if event == "command":
                self.events.append(json.loads(json.dumps(data, default=str)))
            publish(event, data)

        self.svc.bus.publish = spy
        self.tracker = self.svc.commands
        self.tracker.resend_after = 0.3
        self.tracker.max_sends = 3
        self.tracker.keep_ended = 60.0

    def send(self, value: Any, prop: str = "state", headers: dict[str, str] = OP) -> Any:
        return self.c.post(CMD, json={"property": prop, "value": value}, headers=headers)

    def state(self, payload: dict[str, Any]) -> None:
        report(self.c, PLUG, payload)

    def intents(self, headers: dict[str, str] = OP) -> list[dict[str, Any]]:
        r = self.c.get("/api/v1/commands", headers=headers)
        assert r.status_code == 200, r.text
        return r.json()

    def one(self, intent_id: str) -> dict[str, Any]:
        return next(i for i in self.intents() if i["id"] == intent_id)


def wait(cond: Callable[[], bool], timeout: float = 5.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.02)
    raise AssertionError("condition not met in time")


@pytest.fixture
def stack(settings: Settings) -> Iterator[Stack]:
    app = create_app(
        settings,
        site_config(features={"control": True}),
        verifier=HeaderVerifier(),
        background=False,
        transports=TRANSPORTS,
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        describe(c, catalog())
        s = Stack(c)
        s.state({"state": "ON", "led_brightness": 50})
        yield s


# ---------------------------------------------------------------- criterion 1, 2, 3
def test_matching_state_applies_the_intent(stack: Stack) -> None:
    r = stack.send("OFF")
    assert r.status_code == 202
    intent = r.json()["intent"]
    assert intent["status"] == "pending" and intent["sends"] == 1
    stack.state({"state": "OFF"})
    assert stack.one(intent["id"])["status"] == "applied"


def test_numeric_values_match_as_numbers(stack: Stack) -> None:
    a = stack.send(21, "led_brightness").json()["intent"]
    stack.state({"led_brightness": 21.0})
    assert stack.one(a["id"])["status"] == "applied"


def test_a_number_does_not_match_a_string(stack: Stack) -> None:
    a = stack.send(21, "led_brightness").json()["intent"]
    stack.state({"led_brightness": "21"})
    assert stack.one(a["id"])["status"] == "pending"


def test_held_state_and_earlier_messages_do_not_apply(stack: Stack) -> None:
    # The plug already reports ON: recording an intent for ON does not apply it by itself.
    a = stack.send("ON").json()["intent"]
    assert stack.one(a["id"])["status"] == "pending"
    # A different property's message does not apply it either.
    stack.state({"led_brightness": 40})
    assert stack.one(a["id"])["status"] == "pending"


def test_a_republish_with_the_value_applies_the_intent(stack: Stack) -> None:
    stack.state({"state": "ON", "last_seen": "2026-12-03T10:00:00Z"})
    a = stack.send("ON").json()["intent"]
    # Every value is one Sensable holds, with a string last_seen: Ingest skips it as a republish.
    stack.state({"state": "ON", "last_seen": "2026-12-03T10:00:00Z"})
    assert stack.one(a["id"])["status"] == "applied"


# ---------------------------------------------------------------- criterion 4
def test_resends_then_not_confirmed(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    wait(lambda: stack.one(a["id"])["status"] == "not_confirmed")
    assert stack.mqtt.sets() == [(f"{T}/greenhouse_plug/set", {"state": "OFF"})] * 3
    assert stack.one(a["id"])["sends"] == 3


def test_max_sends_bounds_the_sends(stack: Stack) -> None:
    stack.tracker.max_sends = 2
    a = stack.send("OFF").json()["intent"]
    assert a["max_sends"] == 2
    wait(lambda: stack.one(a["id"])["status"] == "not_confirmed")
    assert len(stack.mqtt.sets()) == 2


def test_a_match_stops_the_resends(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    stack.state({"state": "OFF"})
    time.sleep(stack.tracker.resend_after * 2.5)
    assert len(stack.mqtt.sets()) == 1
    assert stack.one(a["id"])["status"] == "applied"


# ---------------------------------------------------------------- criterion 5, 6
def test_resend_to_a_hidden_device_ends_it(stack: Stack, monkeypatch: pytest.MonkeyPatch) -> None:
    a = stack.send("OFF").json()["intent"]
    monkeypatch.setattr(stack.svc.registry.settings, "hidden", lambda d: d.id == PLUG)
    wait(lambda: stack.tracker.get(a["id"]).status == "not_confirmed")
    assert len(stack.mqtt.sets()) == 1


def test_resend_to_a_gone_device_ends_it(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    describe(stack.c, [d for d in catalog() if d["id"] != PLUG])
    wait(lambda: stack.tracker.get(a["id"]).status == "not_confirmed")
    assert len(stack.mqtt.sets()) == 1


def test_resend_with_mqtt_down_ends_it(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    stack.svc.transports.connection("bench").client = None
    wait(lambda: stack.one(a["id"])["status"] == "not_confirmed")
    assert len(stack.mqtt.sets()) == 1


@pytest.mark.parametrize(
    "error",
    [aiomqtt.MqttError("Operation timed out"), aiomqtt.MqttCodeError(7, "connection lost")],
)
def test_resend_whose_publish_raises_ends_it(stack: Stack, error: Exception) -> None:
    # What aiomqtt's Client.publish raises when the broker fails mid-publish.
    a = stack.send("OFF").json()["intent"]
    stack.mqtt.fail = error
    wait(lambda: stack.one(a["id"])["status"] == "not_confirmed")


def test_resend_after_a_rename_uses_the_new_name(stack: Stack) -> None:
    stack.send("OFF")
    renamed = [{**d, "name": "potting_plug"} if d["id"] == PLUG else d for d in catalog()]
    describe(stack.c, renamed)
    wait(lambda: len(stack.mqtt.sets()) >= 2)
    assert stack.mqtt.sets()[1] == (f"{T}/potting_plug/set", {"state": "OFF"})


# ---------------------------------------------------------------- criterion 7, 8
def test_a_new_command_replaces_the_pending_one(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    b = stack.send("ON").json()["intent"]
    assert stack.one(a["id"])["status"] == "replaced"
    assert stack.one(b["id"])["status"] == "pending"
    ends = [(e["id"], e["status"]) for e in stack.events]
    assert ends.index((a["id"], "replaced")) < ends.index((b["id"], "pending"))


def test_toggle_records_nothing_and_replaces(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    r = stack.send("TOGGLE")
    assert r.status_code == 202
    assert r.json()["status"] == "sent" and r.json()["intent"] is None
    assert [i["id"] for i in stack.intents()] == [a["id"]]
    assert stack.one(a["id"])["status"] == "replaced"


def test_failed_first_send_leaves_nothing(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    before = len(stack.events)
    stack.mqtt.fail = RuntimeError("MQTT not connected")
    r = stack.send("ON")
    assert r.status_code == 503
    stack.mqtt.fail = None
    # Audited before the publish (#142): the refused command has its entry beside the first's.
    assert [row["action"] for row in audits(stack.c)].count("device.command") == 2
    assert [i["id"] for i in stack.intents()] == [a["id"]]
    assert stack.one(a["id"])["status"] == "pending"
    assert len(stack.events) == before


@pytest.mark.parametrize(
    "error",
    [aiomqtt.MqttError("Operation timed out"), aiomqtt.MqttCodeError(7, "connection lost")],
)
def test_first_send_whose_publish_raises_answers_503(stack: Stack, error: Exception) -> None:
    # #142: what aiomqtt's Client.publish raises when the broker fails mid-publish.
    stack.mqtt.fail = error
    assert stack.send("OFF").status_code == 503
    assert stack.intents() == [] and stack.events == []
    # Audited before the publish, so the refused command still has its entry.
    assert [r["action"] for r in audits(stack.c)].count("device.command") == 1


def test_a_command_that_cannot_be_audited_is_not_sent(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    # #142: the audit entry is written before the publish, so a failed write sends nothing.
    async def broken(*_: Any) -> None:
        raise RuntimeError("database is locked")

    monkeypatch.setattr(stack.svc.storage, "audit", broken)
    with pytest.raises(RuntimeError, match="database is locked"):
        stack.send("OFF")
    assert stack.mqtt.sets() == []
    assert stack.intents() == [] and stack.events == []


# ---------------------------------------------------------------- criterion 9
def test_ended_intents_are_kept_then_dropped(stack: Stack) -> None:
    stack.tracker.keep_ended = 0.3
    a = stack.send("OFF").json()["intent"]
    stack.state({"state": "OFF"})
    assert stack.one(a["id"])["status"] == "applied"
    time.sleep(0.5)
    assert stack.intents() == []


# ---------------------------------------------------------------- criterion 10
def test_post_answers_pending_with_the_intent(stack: Stack) -> None:
    r = stack.send("OFF")
    body = r.json()
    assert body["status"] == "pending"
    i = body["intent"]
    assert set(i) == {
        "id",
        "device",
        "property",
        "value",
        "status",
        "sends",
        "max_sends",
        "created",
        "deadline",
        "ended",
    }
    assert (i["device"], i["property"], i["value"]) == (PLUG, "state", "OFF")
    assert i["deadline"] is not None and i["ended"] is None


def test_refused_commands_leave_no_intent(stack: Stack) -> None:
    assert stack.send("OFF", headers={**H, **VIEWER}).status_code == 403
    assert stack.send("MAYBE").status_code == 422
    r = stack.c.post(
        "/api/v1/devices/nope/commands", json={"property": "state", "value": "ON"}, headers=OP
    )
    assert r.status_code == 404
    assert stack.intents() == [] and stack.events == []


def test_control_off_records_nothing(settings: Settings) -> None:
    app = create_app(
        settings, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        describe(c, catalog())
        s = Stack(c)
        assert s.send("OFF").status_code == 403
        assert s.intents() == [] and s.events == [] and s.mqtt.sets() == []


def test_close_cancels_the_resends(stack: Stack) -> None:
    # The app's lifespan calls close() on shutdown (Behavior 10).
    task = stack.tracker.get(stack.send("OFF").json()["intent"]["id"]).task

    async def close() -> None:
        stack.tracker.close()
        await asyncio.sleep(0)

    stack.c.portal.call(close)  # type: ignore[union-attr]
    assert task is not None and task.cancelled()


# ---------------------------------------------------------------- criterion 11
def test_list_is_for_viewers_newest_first(stack: Stack) -> None:
    a = stack.send(30, "led_brightness").json()["intent"]
    b = stack.send("OFF").json()["intent"]
    items = stack.intents(headers=VIEWER)
    assert [i["id"] for i in items] == [b["id"], a["id"]]
    text = json.dumps(items)
    assert "op@example.com" not in text and "greenhouse_plug" not in text


def test_list_refuses_an_unauthenticated_request(stack: Stack) -> None:
    r = stack.c.get("/api/v1/commands", headers={"X-Test-User": ""})
    assert r.status_code == 401


def test_list_leaves_out_hidden_and_gone_devices(
    stack: Stack, monkeypatch: pytest.MonkeyPatch
) -> None:
    stack.send("OFF")
    monkeypatch.setattr(stack.svc.registry.settings, "hidden", lambda d: d.id == PLUG)
    assert stack.intents() == []
    monkeypatch.undo()
    assert len(stack.intents()) == 1
    describe(stack.c, [d for d in catalog() if d["id"] != PLUG])
    assert stack.intents() == []


# ---------------------------------------------------------------- criterion 12, 13
def test_each_change_publishes_an_event(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    wait(lambda: stack.one(a["id"])["sends"] == 2)
    stack.state({"state": "OFF"})
    mine = [(e["status"], e["sends"]) for e in stack.events if e["id"] == a["id"]]
    assert mine == [("pending", 1), ("pending", 2), ("applied", 2)]


def test_one_audit_entry_however_many_sends(stack: Stack) -> None:
    a = stack.send("OFF").json()["intent"]
    wait(lambda: stack.one(a["id"])["status"] == "not_confirmed")
    assert [r["action"] for r in audits(stack.c)].count("device.command") == 1


# ---------------------------------------------------------------- criterion 14
def test_environment_sets_the_numbers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SENSABLE_COMMAND_RESEND_AFTER", "7.5")
    monkeypatch.setenv("SENSABLE_COMMAND_MAX_SENDS", "5")
    s = Settings()
    assert (s.command_resend_after, s.command_max_sends) == (7.5, 5)
    d = Settings.model_fields
    assert (d["command_resend_after"].default, d["command_max_sends"].default) == (15.0, 3)


def test_the_tracker_takes_its_numbers_from_settings(settings: Settings) -> None:
    custom = settings.model_copy(update={"command_resend_after": 7.5, "command_max_sends": 5})
    app = create_app(
        custom, site_config(), verifier=HeaderVerifier(), background=False, transports=TRANSPORTS
    )
    with TestClient(app, base_url="https://sensable.test") as c:
        t = c.app.state.svc.commands  # type: ignore[attr-defined]
        assert (t.resend_after, t.max_sends) == (7.5, 5)
