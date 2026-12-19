# SPDX-License-Identifier: Apache-2.0
"""The running generic transport: its three topics turned into events, and its writes.

Topics, under the base topic (docs/specs/transports.md, "The generic JSON schema"):
  <base>/<id>/state         a JSON object of property to value
  <base>/<id>/availability  online or offline, plain text
  <base>/<id>/meta          the device's self-description, retained
  <base>/<id>/set           Sensable's writes, a JSON object of property to value
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import TYPE_CHECKING, Any

from ...properties import DeviceInfo
from ...remote import confirms_by_spec
from .. import (
    Availability,
    Core,
    DeviceSeen,
    Event,
    ParseError,
    Report,
    Subscription,
    Transport,
)
from .meta import MAX_PROPERTIES, property_name, read_meta
from .settings import GenericSettings

if TYPE_CHECKING:
    from ...registry import Device

FROM_DEVICES = ("state", "availability", "meta")


def _scalar(v: Any) -> bool:
    """A JSON scalar Sensable keeps: a string, a boolean, null or a finite number."""
    if isinstance(v, float):
        return math.isfinite(v)
    return v is None or isinstance(v, str | bool | int)


def _json(v: Any) -> str:
    return json.dumps(v, sort_keys=True)


class Generic:
    def __init__(self, plugin: Transport, settings: GenericSettings, core: Core) -> None:
        self.plugin = plugin
        self.core = core
        self.base = settings.base_topic

    def subscriptions(self) -> list[Subscription]:
        return [Subscription(f"{self.base}/+/{kind}", 1) for kind in FROM_DEVICES]

    def size_limits(self) -> list[tuple[str, int]]:
        return []

    def parse(self, topic: str, payload: bytes, now: datetime, retained: bool) -> list[Event]:
        segment, kind = self._split(topic)
        device_id = f"generic:{segment}"
        if kind == "availability":
            if payload in (b"online", b"offline"):
                return [Availability(device_id, payload.decode(), name=segment)]
            return []
        if kind == "meta":
            if not payload:
                # A retained meta cleared: the device's specs come from inference again.
                if device_id not in self.core.registry.by_id:
                    return []
                return [DeviceSeen(DeviceInfo(id=device_id, friendly_name=segment))]
            return [DeviceSeen(read_meta(device_id, segment, payload))]
        return [self._state(device_id, segment, payload, retained)]

    def _split(self, topic: str) -> tuple[str, str]:
        """(ID segment, topic kind); ``ParseError`` for any other topic or an ID outside the
        pattern."""
        rest = topic.removeprefix(self.base + "/")
        parts = rest.split("/")
        if rest == topic or len(parts) != 2 or parts[1] not in FROM_DEVICES:
            raise ParseError(f"not a generic device topic: {topic!r}")
        if not self.plugin.id_pattern.fullmatch(parts[0]):
            raise ParseError(f"device ID outside the pattern: {parts[0]!r}")
        return parts[0], parts[1]

    def _state(self, device_id: str, segment: str, payload: bytes, retained: bool) -> Report:
        try:
            data = json.loads(payload)
        except (UnicodeDecodeError, ValueError) as exc:
            raise ParseError("not JSON") from exc
        if not isinstance(data, dict):
            raise ParseError("not a JSON object")
        dev = self.core.registry.by_id.get(device_id)
        held = dev.state if dev else {}
        room = MAX_PROPERTIES - len(held)
        values: dict[str, Any] = {}
        for key, value in data.items():
            if not property_name(key) or not _scalar(value):
                continue
            if key not in held:
                if room <= 0:
                    continue
                room -= 1
            values[key] = value
        # A retained state is the broker replaying it on connect: a republish when it carries
        # nothing Sensable does not already hold.
        republish = retained and all(
            k in held and _json(held[k]) == _json(v) for k, v in values.items()
        )
        return Report(device_id, values, republish=republish, name=segment)

    # ---------------------------------------------------------------- writes
    async def write(self, device: Device, key: str, value: Any) -> None:
        if self.plugin.refusal(device.id) is not None:
            raise RuntimeError(f"refused to write to {device.id!r}")
        segment = device.id.partition(":")[2]
        await self.core.publish(f"{self.base}/{segment}/set", {key: value})

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool:
        return confirms_by_spec(device, key, value, report)

    def delayed(self, device: Device) -> bool:
        return False

    def health(self) -> dict[str, Any]:
        return {"upstream": None, "facts": [], "details": {}}
