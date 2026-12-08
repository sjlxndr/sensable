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
  <base>/ignored       anything: no event
Anything else, or a payload that is not a JSON object, is a ``ParseError``.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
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
    Health,
    ParseError,
    Report,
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

    def subscriptions(self) -> list[Subscription]:
        return [Subscription(f"{self.base}/#")]

    def size_limits(self) -> list[tuple[str, int]]:
        return [(self.big, 1 << 20)]

    def parse(self, topic: str, payload: bytes, now: datetime) -> list[Event]:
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


def provisional(device_id: str) -> bool:
    return device_id.split(":", 1)[1].startswith("tmp-")


transport = Transport(
    kind="bench",
    title="Bench",
    namespaces=("bench", "shared"),
    id_pattern=re.compile(r"[a-z0-9-]{1,32}"),
    capabilities=frozenset(Capability),
    settings_model=BenchSettings,
    build=Bench,
    provisional=provisional,
)
