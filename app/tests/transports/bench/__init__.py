# SPDX-License-Identifier: Apache-2.0
"""A throwaway transport with every capability, for the core's tests.

Each message under its base topic maps onto one neutral event, naming the device's whole ID, so
a test can send the core any event, refused ones included:

  <base>/seen          {"id", "name", "type"?, "model"?, "vendor"?, "description"?,
                        "power_source"?, "specs"?: {property: PropertySpec fields},
                        "replaces"?}
  <base>/list          {"ids": [...]}
  <base>/state         {"id", "values": {...}, "name"?, "republish"?}
  <base>/availability  {"id", "state", "name"?}
  <base>/failed        {"id", "request"}
  <base>/health        {"upstream"}
  <base>/pairing       {"opener"?}: the join window opened
  <base>/ignored       anything: no event
Anything else, or a payload that is not a JSON object, is a ``ParseError``.

A device's firmware status is its reported ``firmware`` value, an object in ``FirmwareStatus``'s
shape; a check or an update publishes ``<base>/<name>/firmware/<action>`` and hands back an answer
the test gives through ``answer``.

Its setup hook, for the core's setup tests: the profile ``bench``, the Mosquitto user ``bench_gw``,
ACL lines under its base topic, a route to ``bench.<domain>`` with ``SENSABLE_BENCH_ROUTE``, the
certificate name ``bench.<domain>``, and ``data/bench/channel.txt`` holding
``SENSABLE_BENCH_CHANNEL``, which must be a number.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from pydantic_settings import SettingsConfigDict

from sensable.properties import DeviceInfo, PropertySpec
from sensable.registry import Device
from sensable.remote import confirms_by_spec
from sensable.transports import (
    Availability,
    Capability,
    Core,
    DeviceList,
    DeviceSeen,
    Event,
    FirmwareAnswer,
    FirmwareStatus,
    Health,
    PairingOpened,
    ParseError,
    Report,
    Route,
    Setup,
    SetupEnv,
    SetupPart,
    Subscription,
    Transport,
    TransportError,
    TransportSettings,
    WriteFailed,
)

INFO = ("type", "model", "vendor", "description", "power_source")


class BenchSettings(TransportSettings):
    model_config = SettingsConfigDict(env_prefix="SENSABLE_BENCH_")
    url: str = "mqtt://127.0.0.1:1"
    base_topic: str = "bench"


class Bench:
    """The running transport. ``renamed`` and ``removed`` record what the rename and remove
    capabilities were asked; ``refuse`` makes them fail with that status."""

    def __init__(self, plugin: Transport, settings: TransportSettings, core: Core) -> None:
        self.plugin = plugin
        self.settings = settings
        self.core = core
        self.base = getattr(settings, "base_topic", plugin.kind)
        self.upstream: str | None = None
        self.renamed: list[tuple[str, str]] = []
        self.removed: list[tuple[str, bool]] = []
        self.refuse: int | None = None
        self.big = f"{self.base}/big"
        # Each check or update asked for: (device ID, action, its pending answer).
        self.asked: list[tuple[str, str, asyncio.Future[FirmwareAnswer]]] = []
        # Each message parsed: (topic, its retain flag).
        self.parsed: list[tuple[str, bool]] = []

    def subscriptions(self) -> list[Subscription]:
        return [Subscription(f"{self.base}/#")]

    def size_limits(self) -> list[tuple[str, int]]:
        return [(self.big, 1 << 20)]

    def parse(
        self, topic: str, payload: bytes, now: datetime, retained: bool = False
    ) -> list[Event]:
        self.parsed.append((topic, retained))
        rest = topic.removeprefix(self.base + "/")
        if rest in ("ignored", "big"):
            return []
        try:
            data = json.loads(payload)
        except ValueError as exc:
            raise ParseError("not JSON") from exc
        if not isinstance(data, dict):
            raise ParseError("not a JSON object")
        if rest == "seen":
            specs = {
                k: PropertySpec(**{"property": k, "name": k, **v})
                for k, v in (data.get("specs") or {}).items()
            }
            info = DeviceInfo(
                id=data["id"],
                friendly_name=data["name"],
                properties=specs,
                **{k: data.get(k) for k in INFO},
            )
            return [DeviceSeen(info, replaces=data.get("replaces"))]
        if rest == "list":
            return [DeviceList(frozenset(data["ids"]))]
        if rest == "state":
            return [
                Report(
                    data["id"],
                    data["values"],
                    republish=bool(data.get("republish")),
                    name=data.get("name"),
                )
            ]
        if rest == "availability":
            return [Availability(data["id"], data["state"], name=data.get("name"))]
        if rest == "failed":
            return [WriteFailed(data["id"], data["request"])]
        if rest == "health":
            self.upstream = data["upstream"]
            return [Health()]
        if rest == "pairing":
            return [PairingOpened(data.get("opener"))]
        raise ParseError(f"no such topic {rest!r}")

    async def write(self, device: Device, key: str, value: Any) -> None:
        await self.core.publish(f"{self.base}/{device.friendly_name}/set", {key: value})

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool:
        return confirms_by_spec(device, key, value, report)

    def delayed(self, device: Device) -> bool:
        return False

    def health(self) -> dict[str, Any]:
        return {
            "upstream": self.upstream,
            "facts": [{"label": "Bench", "value": self.base}],
            "details": {},
        }

    async def rename(self, device: Device, name: str, actor: str) -> str:
        if self.refuse is not None:
            raise TransportError(self.refuse, "refused")
        self.renamed.append((device.id, name))
        return name

    async def remove(self, device: Device, force: bool, actor: str) -> None:
        if self.refuse is not None:
            raise TransportError(self.refuse, "refused")
        self.removed.append((device.id, force))

    def firmware(self, device: Device) -> FirmwareStatus | None:
        raw = device.state.get("firmware")
        if not isinstance(raw, dict):
            return None
        return FirmwareStatus(
            **{f.name: raw.get(f.name) for f in dataclasses.fields(FirmwareStatus)}
        )

    async def check(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        return await self._ask(device, "check")

    async def update(self, device: Device) -> asyncio.Future[FirmwareAnswer]:
        return await self._ask(device, "update")

    async def _ask(self, device: Device, action: str) -> asyncio.Future[FirmwareAnswer]:
        await self.core.publish(f"{self.base}/{device.friendly_name}/firmware/{action}", {})
        answer: asyncio.Future[FirmwareAnswer] = asyncio.get_running_loop().create_future()
        self.asked.append((device.id, action, answer))
        return answer

    def answer(self, index: int, answer: FirmwareAnswer) -> None:
        """Resolve the ``index``th check or update asked for; once the core has stopped waiting
        for it, the answer goes nowhere."""
        pending = self.asked[index][2]
        if not pending.done():
            pending.set_result(answer)


def provisional(device_id: str) -> bool:
    return device_id.split(":", 1)[1].startswith("tmp-")


SETUP_KEYS = frozenset(
    {
        "SENSABLE_BENCH_BASE_TOPIC",
        "SENSABLE_BENCH_MAX_DEVICES",
        "SENSABLE_BENCH_CHANNEL",
        "SENSABLE_BENCH_ROUTE",
    }
)


def plan(env: SetupEnv) -> SetupPart:
    base = env.get("SENSABLE_BENCH_BASE_TOPIC", "bench")
    channel = env.get("SENSABLE_BENCH_CHANNEL", "1")
    if not channel.isdigit():
        env.error("SENSABLE_BENCH_CHANNEL must be a number")
    app_env = {"SENSABLE_BENCH_BASE_TOPIC": base}
    if env.get("SENSABLE_BENCH_MAX_DEVICES"):
        app_env["SENSABLE_BENCH_MAX_DEVICES"] = env.get("SENSABLE_BENCH_MAX_DEVICES")
    acl = {"bench_gw": [f"topic readwrite {base}/#"], "sensable": [f"topic read {base}/#"]}
    if env.simulator:
        acl["simulator"] = [f"topic readwrite {base}/#"]
    host = f"bench.{env.domain}"
    routes = (
        [Route(host, "http://bench:80", websockets=True)]
        if env.flag("SENSABLE_BENCH_ROUTE")
        else []
    )

    def render(secrets: Path) -> list[str]:
        out = env.root / "data" / "bench" / "channel.txt"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(channel + "\n")
        return ["wrote data/bench/channel.txt"]

    return SetupPart(
        app_env=app_env,
        users=("bench_gw",),
        acl=acl,
        routes=routes,
        names=[host],
        render=render,
    )


transport = Transport(
    kind="bench",
    title="Bench",
    namespaces=("bench", "shared"),
    id_pattern=re.compile(r"[a-z0-9-]{1,32}"),
    capabilities=frozenset(Capability),
    settings_model=BenchSettings,
    build=Bench,
    provisional=provisional,
    setup=Setup(keys=SETUP_KEYS, plan=plan, profile="bench"),
)
