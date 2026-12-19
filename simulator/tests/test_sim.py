# SPDX-License-Identifier: Apache-2.0
import asyncio
import json
import math
import time
from collections.abc import AsyncIterator
from typing import Any

import aiomqtt
import pytest

import sensable_sim.__main__ as cli
from sensable_sim.__main__ import Simulator
from sensable_sim.sim import Environment, bridge_devices, parse_devices, step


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


def _decoded(payload: str | bytes) -> Any:
    """A published payload as JSON; plain text, as a generic availability is, as itself."""
    try:
        return json.loads(payload)
    except ValueError:
        return payload.decode() if isinstance(payload, bytes) else payload


class FakeClient:
    """Records each publish; a zero-byte payload is recorded as None."""

    def __init__(self) -> None:
        self.out: list[tuple[str, Any]] = []
        self.retained: list[str] = []

    async def publish(
        self, topic: str, payload: str | bytes, qos: int = 0, retain: bool = False
    ) -> None:
        self.out.append((topic, _decoded(payload) if len(payload) else None))
        if retain:
            self.retained.append(topic)


DEVICES = "th:SNZB-02WD,plug:3RSP02028BZ"


def _sim() -> Simulator:
    sim = Simulator(parse_devices(DEVICES), "z2m", 1, 5, 25)
    sim.interview_s = 0
    return sim


def test_permit_join_request_updates_info_and_answers() -> None:
    async def go() -> list[tuple[str, dict[str, Any]]]:
        sim, c = _sim(), FakeClient()
        await sim.on_request(c, "permit_join", {"time": 60, "device": "plug", "transaction": "t1"})
        await sim.on_request(c, "permit_join", {"time": 255, "transaction": "t2"})
        await sim.on_request(c, "permit_join", {"time": 0, "transaction": "t3"})
        return c.out

    out = asyncio.run(go())
    info = [p for t, p in out if t == "z2m/bridge/info"]
    assert info[0]["permit_join"] is True and info[0]["permit_join_end"] > 1e12  # epoch ms
    assert info[-1]["permit_join"] is False and info[-1]["permit_join_end"] is None
    resp = [p for t, p in out if t == "z2m/bridge/response/permit_join"]
    assert [(r["status"], r["transaction"]) for r in resp] == [
        ("ok", "t1"),
        ("error", "t2"),
        ("ok", "t3"),
    ]
    assert resp[0]["data"] == {"time": 60, "device": "plug"}


def test_remove_request() -> None:
    async def go() -> tuple[Simulator, list[tuple[str, dict[str, Any]]]]:
        sim, c = _sim(), FakeClient()
        sim.devices["th"].online = False
        await sim.on_request(c, "device/remove", {"id": sim.devices["th"].ieee, "transaction": "a"})
        await sim.on_request(c, "device/remove", {"id": "th", "force": True, "transaction": "b"})
        await sim.on_request(c, "device/remove", {"id": "plug", "transaction": "c"})
        await sim.on_request(c, "device/remove", {"id": "gone", "transaction": "d"})
        return sim, c.out

    sim, out = asyncio.run(go())
    resp = [p["status"] for t, p in out if t == "z2m/bridge/response/device/remove"]
    assert resp == ["error", "ok", "ok", "error"]
    assert sim.devices == {}
    leaves = [p["data"]["friendly_name"] for t, p in out if t == "z2m/bridge/event"]
    assert leaves == ["plug"]  # a forced remove has no leave
    last_catalog = [p for t, p in out if t == "z2m/bridge/devices"][-1]
    assert [d["type"] for d in last_catalog] == ["Coordinator"]


def test_join_only_while_permitted() -> None:
    async def go() -> tuple[Simulator, list[tuple[str, Any]]]:
        sim, c = _sim(), FakeClient()
        await sim.join(c, "new", "SNZB-02WD")  # closed: refused
        assert len(sim.devices) == 2
        await sim.on_request(c, "permit_join", {"time": 30})
        await sim.join(c, "new", "SNZB-02WD")
        return sim, c.out

    sim, out = asyncio.run(go())
    events = [(p["type"], p["data"].get("status")) for t, p in out if t == "z2m/bridge/event"]
    assert events == [
        ("device_joined", None),
        ("device_interview", "started"),
        ("device_interview", "successful"),
    ]
    assert len(sim.devices) == 3


def _joined() -> tuple[Simulator, FakeClient, str]:
    """A simulator with one device joined through `join`, and that device's IEEE address."""

    async def go() -> tuple[Simulator, FakeClient]:
        sim, c = _sim(), FakeClient()
        await sim.on_request(c, "permit_join", {"time": 30})
        await sim.join(c, "new", "SNZB-02WD")
        return sim, c

    sim, c = asyncio.run(go())
    joined = next(p for t, p in c.out if t == "z2m/bridge/event")
    return sim, c, joined["data"]["ieee_address"]


def test_a_joined_device_is_named_by_its_ieee_address() -> None:
    sim, c, ieee = _joined()
    assert sim.devices[ieee].name == ieee
    catalog = [p for t, p in c.out if t == "z2m/bridge/devices"][-1]
    (new,) = [d for d in catalog if d["ieee_address"] == ieee]
    assert new["friendly_name"] == ieee
    assert ("z2m/" + ieee + "/availability", {"state": "online"}) in c.out


def test_control_finds_a_device_by_either_name() -> None:
    async def go() -> list[tuple[str, Any]]:
        sim, c = _sim(), FakeClient()
        ieee = sim.devices["th"].ieee
        await sim.control(c, {"action": "offline", "device": ieee})
        await sim.control(c, {"action": "online", "device": "th"})
        return c.out

    assert asyncio.run(go()) == [
        ("z2m/th/availability", {"state": "offline"}),
        ("z2m/th/availability", {"state": "online"}),
    ]


def _rename(sim: Simulator, body: dict[str, Any]) -> FakeClient:
    async def go() -> FakeClient:
        c = FakeClient()
        await sim.on_request(c, "device/rename", body)
        return c

    return asyncio.run(go())


def test_rename_clears_the_old_topics_republishes_and_answers() -> None:
    sim = _sim()
    sim.devices["th"].last_reported = {"temperature": 20.5, "humidity": 60}
    c = _rename(sim, {"from": "th", "to": "  shed_th ", "transaction": "t1"})
    assert [t for t, _ in c.out] == [
        "z2m/th",
        "z2m/th/availability",
        "z2m/bridge/devices",
        "z2m/shed_th",
        "z2m/shed_th/availability",
        "z2m/bridge/response/device/rename",
    ]
    assert c.out[0][1] is None and c.out[1][1] is None
    assert {"z2m/th", "z2m/th/availability"} <= set(c.retained)
    assert [d["friendly_name"] for d in c.out[2][1][1:]] == ["shed_th", "plug"]
    assert c.out[3][1] == {"temperature": 20.5, "humidity": 60}
    assert c.out[4][1] == {"state": "online"}
    assert c.out[5][1] == {
        "data": {"from": "th", "to": "shed_th", "homeassistant_rename": False},
        "status": "ok",
        "transaction": "t1",
    }
    assert set(sim.devices) == {"shed_th", "plug"} and sim.devices["shed_th"].name == "shed_th"


def test_rename_by_ieee_of_a_device_that_has_not_reported_republishes_no_state() -> None:
    sim, _, ieee = _joined()
    c = _rename(sim, {"from": ieee, "to": "potting_th"})
    assert [t for t, _ in c.out] == [
        f"z2m/{ieee}",
        f"z2m/{ieee}/availability",
        "z2m/bridge/devices",
        "z2m/potting_th/availability",
        "z2m/bridge/response/device/rename",
    ]
    assert c.out[-1][1]["status"] == "ok"
    assert "potting_th" in sim.devices and ieee not in sim.devices


@pytest.mark.parametrize(
    "to",
    ["", "   ", "/shed", "shed/", "shed\x07", "shed/12", "shed+1", "shed#"],
    ids=["empty", "blank", "lead-slash", "trail-slash", "control", "slash-digits", "plus", "hash"],
)
def test_rename_refuses_a_name_zigbee2mqtt_refuses(to: str) -> None:
    sim = _sim()
    c = _rename(sim, {"from": "th", "to": to, "transaction": "t2"})
    ((topic, resp),) = c.out
    assert topic == "z2m/bridge/response/device/rename"
    assert resp["status"] == "error" and resp["data"] == {} and resp["error"]
    assert resp["transaction"] == "t2"
    assert set(sim.devices) == {"th", "plug"}


def test_rename_refuses_a_name_in_use_and_an_unknown_device() -> None:
    sim = _sim()
    own, other = sim.devices["th"].ieee, sim.devices["plug"].ieee
    for to in ("th", "plug", own, other):
        c = _rename(sim, {"from": "th", "to": to})
        assert c.out == [
            (
                "z2m/bridge/response/device/rename",
                {"data": {}, "status": "error", "error": f"friendly_name '{to}' is already in use"},
            )
        ]
    c = _rename(sim, {"from": "nope", "to": "x"})
    assert c.out[-1][1]["error"] == "Device 'nope' does not exist"


def _request(sim: Simulator, req: str, body: dict[str, Any]) -> FakeClient:
    async def go() -> FakeClient:
        c = FakeClient()
        await sim.on_request(c, req, body)
        return c

    return asyncio.run(go())


def test_interview_of_an_online_device_by_either_name() -> None:
    sim = _sim()
    th = sim.devices["th"]
    for key in ("th", th.ieee):
        c = _request(sim, "device/interview", {"id": key, "transaction": "t1"})
        assert [t for t, _ in c.out] == [
            "z2m/bridge/event",
            "z2m/bridge/event",
            "z2m/bridge/devices",
            "z2m/bridge/response/device/interview",
        ]
        ident = {"friendly_name": "th", "ieee_address": th.ieee}
        assert c.out[0][1] == {"type": "device_interview", "data": {**ident, "status": "started"}}
        done = c.out[1][1]["data"]
        assert done["status"] == "successful" and done["supported"] is True
        assert done["definition"]["model"] == "SNZB-02WD"
        assert c.out[3][1] == {"data": {"id": key}, "status": "ok", "transaction": "t1"}


def test_interview_of_an_offline_device_fails() -> None:
    sim = _sim()
    th = sim.devices["th"]
    th.online = False
    c = _request(sim, "device/interview", {"id": "th", "transaction": "t2"})
    assert [t for t, _ in c.out] == [
        "z2m/bridge/event",
        "z2m/bridge/event",
        "z2m/bridge/response/device/interview",
    ]
    assert [p["data"]["status"] for _, p in c.out[:2]] == ["started", "failed"]
    assert c.out[2][1] == {
        "data": {},
        "status": "error",
        "error": f"Interview of 'th' ({th.ieee}) failed: Error: device did not respond",
        "transaction": "t2",
    }


def test_configure_answers_for_an_online_device_and_fails_offline() -> None:
    sim = _sim()
    c = _request(sim, "device/configure", {"id": "plug", "transaction": "t3"})
    assert c.out == [
        (
            "z2m/bridge/response/device/configure",
            {"data": {"id": "plug"}, "status": "ok", "transaction": "t3"},
        )
    ]
    sim.devices["plug"].online = False
    c = _request(sim, "device/configure", {"id": sim.devices["plug"].ieee})
    assert c.out == [
        (
            "z2m/bridge/response/device/configure",
            {
                "data": {},
                "status": "error",
                "error": "Failed to configure (device did not respond)",
            },
        )
    ]


@pytest.mark.parametrize("req", ["device/interview", "device/configure"])
def test_maintenance_of_an_unknown_device(req: str) -> None:
    c = _request(_sim(), req, {"id": "nope"})
    assert c.out == [
        (
            f"z2m/bridge/response/{req}",
            {"data": {}, "status": "error", "error": "Device 'nope' does not exist"},
        )
    ]


def test_devices_can_join_and_leave_while_reporting() -> None:
    class PausingClient(FakeClient):
        """Holds the first device report until released, so the loop is mid-iteration."""

        def __init__(self) -> None:
            super().__init__()
            self.paused = asyncio.Event()
            self.release = asyncio.Event()

        async def publish(
            self, topic: str, payload: str, qos: int = 0, retain: bool = False
        ) -> None:
            if not topic.startswith("z2m/bridge") and not self.paused.is_set():
                self.paused.set()
                await self.release.wait()
            await super().publish(topic, payload, qos, retain)

    async def go() -> None:
        sim, c = _sim(), PausingClient()
        await sim.on_request(c, "permit_join", {"time": 30})
        loop = asyncio.create_task(sim.loop(c))
        await c.paused.wait()
        await sim.join(c, "new", "SNZB-02WD")
        await sim.on_request(c, "device/remove", {"id": "th", "force": True})
        c.release.set()
        await asyncio.sleep(0.05)
        assert not loop.done(), loop.exception()
        loop.cancel()

    asyncio.run(go())


# `--` lets a value starting with `-` through argparse as the VALUE rather than an option.
@pytest.mark.parametrize(
    ("value", "error"),
    [
        (["nan"], "must be a finite number"),
        (["NaN"], "must be a finite number"),
        (["inf"], "must be a finite number"),
        (["Infinity"], "must be a finite number"),
        (["--", "-inf"], "must be a finite number"),
        (["warm"], "not a number"),
    ],
    ids=["nan", "NaN", "inf", "Infinity", "-inf", "warm"],
)
def test_ctl_set_refuses_a_value_that_is_not_a_finite_number(
    value: list[str],
    error: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    sent: list[dict[str, Any]] = []

    async def record(msg: dict[str, Any]) -> None:
        sent.append(msg)

    monkeypatch.setattr(cli, "send_control", record)
    with pytest.raises(SystemExit) as exc:
        cli.main(["ctl", "set", "greenhouse_th", "temperature", *value])
    assert exc.value.code == 2
    assert error in capsys.readouterr().err
    assert sent == []


def test_ctl_set_sends_a_finite_value(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    async def record(msg: dict[str, Any]) -> None:
        sent.append(msg)

    monkeypatch.setattr(cli, "send_control", record)
    assert cli.main(["ctl", "set", "greenhouse_th", "temperature", "-2.5"]) == 0
    assert sent == [
        {"action": "set", "device": "greenhouse_th", "property": "temperature", "value": -2.5}
    ]


def _strict(raw: str) -> Any:
    """Parses JSON as Zigbee2MQTT writes it: no NaN, Infinity or -Infinity."""

    def refuse(token: str) -> None:
        raise ValueError(f"{token} is not JSON")

    return json.loads(raw, parse_constant=refuse)


class RawClient:
    def __init__(self) -> None:
        self.out: list[tuple[str, str]] = []

    async def publish(self, topic: str, payload: str, qos: int = 0, retain: bool = False) -> None:
        self.out.append((topic, payload))


def test_published_json_writes_a_non_finite_number_as_null() -> None:
    """As Zigbee2MQTT's serializer does (dist/util/stringify.js in 2.14.3)."""
    c = RawClient()
    payload = {"temperature": math.nan, "a": [math.inf, 1.5], "b": {"c": -math.inf}, "ok": 21.5}
    asyncio.run(_sim().pub(c, "th", payload))
    assert c.out == [
        ("z2m/th", '{"temperature": null, "a": [null, 1.5], "b": {"c": null}, "ok": 21.5}')
    ]
    assert _strict(c.out[0][1])["ok"] == 21.5


def test_an_infinite_override_from_the_control_topic_publishes_null() -> None:
    """The control topic takes any JSON, so a raw publish can bypass `sensable_sim ctl`'s check."""

    async def go() -> list[tuple[str, str]]:
        sim, c = _sim(), RawClient()
        sim.tick = 0.01
        await sim.control(
            c, {"action": "set", "device": "th", "property": "temperature", "value": "inf"}
        )
        loop = asyncio.create_task(sim.loop(c))
        await asyncio.sleep(0.05)
        loop.cancel()
        return c.out

    reports = [_strict(p) for t, p in asyncio.run(go()) if t == "z2m/th"]
    assert reports and all(r["temperature"] is None for r in reports)


class BrokerClient(FakeClient):
    """A connection for `Simulator.run`: `messages` fails with `error`, or waits forever."""

    def __init__(self, error: Exception | None) -> None:
        super().__init__()
        self.error = error

    async def __aenter__(self) -> "BrokerClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        return None

    @property
    def messages(self) -> AsyncIterator[Any]:
        async def stream() -> AsyncIterator[Any]:
            if self.error is not None:
                raise self.error
            await asyncio.Event().wait()
            yield

        return stream()


def test_an_exception_in_the_report_loop_ends_run(monkeypatch: pytest.MonkeyPatch) -> None:
    """`battery` 1e308 overflows `int(2400 + 7 * battery)` in `step` (issue #92)."""
    monkeypatch.setattr(cli, "_client", lambda identifier: BrokerClient(None))
    sim = _sim()
    sim.tick = 0.01
    sim.devices["th"].override["battery"] = 1e308
    with pytest.raises(BaseExceptionGroup) as exc:
        asyncio.run(asyncio.wait_for(sim.run(), 2))
    assert exc.group_contains(OverflowError)


def test_a_broker_error_reconnects(monkeypatch: pytest.MonkeyPatch) -> None:
    connections: list[BrokerClient] = []

    def connect(identifier: str) -> BrokerClient:
        connections.append(BrokerClient(aiomqtt.MqttError("gone") if not connections else None))
        return connections[-1]

    monkeypatch.setattr(cli, "_client", connect)
    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(_sim().run(), 1.5))  # the first retry waits 1 s
    assert len(connections) == 2


def test_a_set_applies_a_writable_config_property_and_the_next_steps_keep_it() -> None:
    """docs/specs/remote-settings.md, Behavior 9."""
    sim = _sim()
    th = sim.devices["th"]
    env = Environment(seed=1)
    now = time.time()
    step(th, env, now, now, 5)
    assert th.state["temperature_units"] == "celsius"

    async def go() -> None:
        await sim.on_set(None, "th", {"temperature_units": "fahrenheit"})  # type: ignore[arg-type]
        await sim.on_set(None, "th", {"temperature_calibration": 99})  # type: ignore[arg-type]
        await sim.on_set(None, "th", {"humidity": 10})  # type: ignore[arg-type]

    asyncio.run(go())
    assert th.state["temperature_units"] == "fahrenheit"
    assert th.state["temperature_calibration"] == 0  # out of range: ignored
    out = step(th, env, now + 600, now + 600, 5)
    assert out is not None and out["temperature_units"] == "fahrenheit"
    assert out["humidity"] != 10  # not a config property: ignored


def test_switch_flips_the_plug_and_reports_at_once() -> None:
    """docs/specs/automations.md, acceptance criterion 15."""
    sim = _sim()
    (plug,) = [d for d in sim.devices.values() if d.model == "3RSP02028BZ"]
    env = Environment(seed=1)
    now = time.time()
    step(plug, env, now, now, 5)
    before = plug.state["state"]

    async def go() -> None:
        await sim.control(None, {"action": "switch", "device": plug.name})  # type: ignore[arg-type]

    asyncio.run(go())
    out = step(plug, env, now + 1, now + 1, 1)
    assert out is not None and out["state"] == ("OFF" if before == "ON" else "ON")


def test_switch_leaves_an_offline_device_and_one_without_state_alone() -> None:
    sim = _sim()
    (plug,) = [d for d in sim.devices.values() if d.model == "3RSP02028BZ"]
    th = sim.devices["th"]
    env = Environment(seed=1)
    now = time.time()
    step(plug, env, now, now, 5)
    step(th, env, now, now, 5)
    before = plug.state["state"]
    plug.online = False

    async def go() -> None:
        await sim.control(None, {"action": "switch", "device": plug.name})  # type: ignore[arg-type]
        await sim.control(None, {"action": "switch", "device": "th"})  # type: ignore[arg-type]

    asyncio.run(go())
    assert plug.state["state"] == before
    assert "state" not in th.state


def test_ctl_accepts_switch(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[dict[str, Any]] = []

    async def capture(msg: dict[str, Any]) -> None:
        sent.append(msg)

    monkeypatch.setattr(cli, "send_control", capture)
    assert cli.main(["ctl", "switch", "greenhouse_plug"]) == 0
    assert sent[0]["action"] == "switch" and sent[0]["device"] == "greenhouse_plug"


# ---------------------------------------------------------------- firmware updates
# docs/specs/firmware-updates.md, Behavior 23.


def test_each_ota_device_reports_an_update_state() -> None:
    sim = _sim()
    env = Environment()
    plug = step(sim.devices["plug"], env, 0, 0, 1)
    th = step(sim.devices["th"], env, 0, 0, 1)
    assert plug is not None and th is not None
    assert plug["update"] == {"state": "available", "installed_version": 1, "latest_version": 2}
    assert th["update"] == {"state": "idle", "installed_version": 1}


@pytest.mark.parametrize(("name", "found"), [("plug", True), ("th", False)])
def test_a_check_answers_from_the_update_state(name: str, found: bool) -> None:
    sim = _sim()
    key = sim.devices[name].ieee
    c = _request(sim, "device/ota_update/check", {"id": key, "transaction": "t9"})
    assert c.out == [
        (
            "z2m/bridge/response/device/ota_update/check",
            {"data": {"id": key, "update_available": found}, "status": "ok", "transaction": "t9"},
        )
    ]


def _update(sim: Simulator, body: dict[str, Any], wait: float) -> FakeClient:
    async def go() -> FakeClient:
        c = FakeClient()
        await sim.on_request(c, "device/ota_update/update", body)
        await asyncio.sleep(wait)
        return c

    return asyncio.run(go())


def test_an_update_reports_progress_then_the_new_version_then_answers() -> None:
    sim = _sim()
    sim.update_s = 0.05
    plug = sim.devices["plug"]
    c = _update(sim, {"id": plug.ieee, "transaction": "t10"}, 0.3)
    states = [p["update"] for t, p in c.out if t == "z2m/plug"]
    assert len(states) >= 3
    progress = [s["progress"] for s in states[:-1]]
    assert all(s["state"] == "updating" for s in states[:-1])
    assert progress == sorted(progress) and progress[0] >= 0 and progress[-1] <= 100
    assert states[-1] == {"state": "idle", "installed_version": 2}
    topic, answer = c.out[-1]
    assert topic == "z2m/bridge/response/device/ota_update/update"
    assert answer["status"] == "ok" and answer["transaction"] == "t10"
    assert answer["data"]["id"] == plug.ieee
    assert "from" in answer["data"] and "to" in answer["data"]
    # The next check finds nothing.
    c = _request(sim, "device/ota_update/check", {"id": "plug"})
    assert c.out[0][1]["data"]["update_available"] is False


def test_an_update_does_not_hold_up_other_requests() -> None:
    sim = _sim()
    sim.update_s = 30

    async def go() -> FakeClient:
        c = FakeClient()
        await sim.on_request(c, "device/ota_update/update", {"id": "plug"})
        await sim.on_request(c, "device/configure", {"id": "th", "transaction": "t11"})
        return c

    c = asyncio.run(go())
    assert ("z2m/bridge/response/device/configure") in [t for t, _ in c.out]
    assert "z2m/bridge/response/device/ota_update/update" not in [t for t, _ in c.out]


def test_the_update_lasts_six_seconds_by_default() -> None:
    assert Simulator(parse_devices(DEVICES), "z2m", 1, 5, 25).update_s == 6.0


@pytest.mark.parametrize("req", ["device/ota_update/check", "device/ota_update/update"])
def test_ota_for_an_offline_device_fails(req: str) -> None:
    sim = _sim()
    sim.update_s = 0
    sim.devices["plug"].online = False
    c = (
        _update(sim, {"id": "plug"}, 0.05)
        if req.endswith("update")
        else _request(sim, req, {"id": "plug"})
    )
    assert c.out[-1] == (
        f"z2m/bridge/response/{req}",
        {"data": {}, "status": "error", "error": "Device didn't respond to OTA request"},
    )


@pytest.mark.parametrize("req", ["device/ota_update/check", "device/ota_update/update"])
def test_ota_for_an_unknown_device(req: str) -> None:
    c = _request(_sim(), req, {"id": "nope"})
    assert c.out == [
        (
            f"z2m/bridge/response/{req}",
            {"data": {}, "status": "error", "error": "Device 'nope' does not exist"},
        )
    ]
