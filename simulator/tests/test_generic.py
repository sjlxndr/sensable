# SPDX-License-Identifier: Apache-2.0
"""The simulator's generic devices (docs/specs/transports.md, Phase 3; criterion 54)."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import aiomqtt
import pytest
from test_sim import _decoded

import sensable_sim.__main__ as cli
from sensable_sim.__main__ import Simulator
from sensable_sim.sim import parse_devices


class FakeClient:
    """Records each publish as (topic, payload, retained)."""

    def __init__(self, incoming: list[tuple[str, bytes]] | None = None) -> None:
        self.out: list[tuple[str, Any, bool]] = []
        self.subscribed: list[str] = []
        self.incoming = incoming or []

    async def __aenter__(self) -> "FakeClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        return None

    async def subscribe(self, topic: str, qos: int = 0) -> None:
        self.subscribed.append(topic)

    async def publish(
        self, topic: str, payload: str | bytes, qos: int = 0, retain: bool = False
    ) -> None:
        self.out.append((topic, _decoded(payload) if len(payload) else None, retain))

    @property
    def messages(self) -> AsyncIterator[Any]:
        async def stream() -> AsyncIterator[Any]:
            for topic, payload in self.incoming:
                yield aiomqtt.Message(topic, payload, 1, False, 0, None)
            await asyncio.Event().wait()

        return stream()


def _sim(generic_base: str = "sensable") -> Simulator:
    return Simulator(parse_devices("th:SNZB-02WD"), "z2m", 1, 5, 25, generic_base=generic_base)


def _announced(base: str = "sensable") -> list[tuple[str, Any, bool]]:
    async def go() -> list[tuple[str, Any, bool]]:
        c = FakeClient()
        await _sim(base).announce(c)  # type: ignore[arg-type]
        return [o for o in c.out if o[0].startswith(f"{base}/")]

    return asyncio.run(go())


def test_the_device_with_meta_publishes_it_retained() -> None:
    out = {t: (p, r) for t, p, r in _announced()}
    meta, retained = out["sensable/shed/meta"]
    assert retained is True
    assert meta["name"] and {p["property"] for p in meta["properties"]} == {
        "temperature",
        "humidity",
    }
    assert all("settable" not in p for p in meta["properties"])


def test_the_device_without_meta_publishes_none() -> None:
    assert not [t for t, _, _ in _announced() if t.startswith("sensable/cellar/meta")]


def test_the_settable_device_describes_its_setting() -> None:
    out = {t: p for t, p, _ in _announced()}
    entries = {p["property"]: p for p in out["sensable/tank/meta"]["properties"]}
    assert entries["interval"]["settable"] is True
    assert entries["interval"]["category"] == "config"


def test_each_device_announces_itself_online_retained() -> None:
    out = {t: (p, r) for t, p, r in _announced()}
    for seg in ("shed", "cellar", "tank"):
        assert out[f"sensable/{seg}/availability"] == ("online", True)


def test_the_base_topic_is_the_one_given() -> None:
    assert {t.split("/", 1)[0] for t, _, _ in _announced("diy")} == {"diy"}


def test_the_settable_device_answers_a_set_with_a_state_carrying_the_value() -> None:
    sim = _sim()
    c = FakeClient([("sensable/tank/set", b'{"interval": 120}')])

    async def go() -> None:
        try:
            async with asyncio.timeout(0.5):
                await sim.serve(c)  # type: ignore[arg-type]
        except TimeoutError:
            pass

    asyncio.run(go())
    states = [p for t, p, _ in c.out if t == "sensable/tank/state"]
    assert states and states[-1]["interval"] == 120


@pytest.mark.parametrize("value", [5, 4000, "120", True, None])
def test_a_set_outside_the_setting_is_ignored(value: Any) -> None:
    sim = _sim()
    body = json.dumps({"interval": value}).encode()
    c = FakeClient([("sensable/tank/set", body)])

    async def go() -> None:
        try:
            async with asyncio.timeout(0.3):
                await sim.serve(c)  # type: ignore[arg-type]
        except TimeoutError:
            pass

    asyncio.run(go())
    assert all(p["interval"] == 60 for t, p, _ in c.out if t == "sensable/tank/state")


def test_the_devices_report_their_state() -> None:
    sim = _sim()
    now = time.time()
    reports = dict(sim.generic.step(now, now))
    assert set(reports) == {"shed", "cellar", "tank"}
    assert {"temperature", "humidity"} <= set(reports["shed"])
    assert "temperature" in reports["cellar"]
    assert reports["tank"]["interval"] == 60


def test_run_subscribes_to_the_generic_set_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    clients: list[FakeClient] = []

    def connect(identifier: str) -> FakeClient:
        clients.append(FakeClient())
        return clients[-1]

    monkeypatch.setattr(cli, "_client", connect)
    with pytest.raises(TimeoutError):
        asyncio.run(asyncio.wait_for(_sim().run(), 0.5))
    assert "sensable/+/set" in clients[0].subscribed
