# SPDX-License-Identifier: Apache-2.0
import asyncio
import json
import math
import time
from collections.abc import AsyncIterator
from typing import Any

import aiomqtt
import pytest

import zbsim.__main__ as cli
from zbsim.__main__ import Simulator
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


class FakeClient:
    def __init__(self) -> None:
        self.out: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, topic: str, payload: str, qos: int = 0, retain: bool = False) -> None:
        self.out.append((topic, json.loads(payload)))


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
    async def go() -> tuple[Simulator, list[tuple[str, dict[str, Any]]]]:
        sim, c = _sim(), FakeClient()
        await sim.join(c, "new", "SNZB-02WD")  # closed: refused
        assert "new" not in sim.devices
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
    assert "new" in sim.devices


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
    """The control topic takes any JSON, so a raw publish can bypass `zbsim ctl`'s check."""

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
