# SPDX-License-Identifier: Apache-2.0
"""Generic devices in Sensable's own JSON schema (docs/specs/transports.md, "The generic JSON
schema"): one with a retained meta, one with none, and one whose meta makes a setting settable."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from typing import Any

import aiomqtt

from .sim import Environment

INTERVAL = {"value_min": 10, "value_max": 3600}


@dataclass
class GenericDevice:
    id: str
    meta: dict[str, Any] | None
    state: dict[str, Any] = field(default_factory=dict)
    last_report: float = -1e9


def devices() -> list[GenericDevice]:
    return [
        GenericDevice(
            "shed",
            {
                "name": "Shed sensor",
                "model": "ESP32-C3 + SHT41",
                "vendor": "DIY",
                "power_source": "battery",
                "properties": [
                    {"property": "temperature", "type": "numeric", "unit": "°C"},
                    {"property": "humidity", "type": "numeric", "unit": "%"},
                ],
            },
        ),
        GenericDevice("cellar", None),
        GenericDevice(
            "tank",
            {
                "name": "Water tank",
                "model": "ESPHome level sensor",
                "power_source": "mains",
                "properties": [
                    {"property": "level", "type": "numeric", "unit": "%"},
                    {
                        "property": "interval",
                        "type": "numeric",
                        "unit": "s",
                        "category": "config",
                        "settable": True,
                        **INTERVAL,
                    },
                ],
            },
            {"interval": 60},
        ),
    ]


class GenericSim:
    """Publishes under ``base``: each device's meta and availability, retained, then its state
    every report period; answers ``<base>/<id>/set`` for the settable device."""

    def __init__(self, base: str, env: Environment, period: float = 30.0) -> None:
        self.base = base
        self.env = env
        self.period = period
        self.devices = {d.id: d for d in devices()}

    async def pub(self, c: aiomqtt.Client, topic: str, payload: Any, retain: bool = False) -> None:
        data = payload if isinstance(payload, str) else json.dumps(payload)
        await c.publish(f"{self.base}/{topic}", data, qos=1, retain=retain)

    async def announce(self, c: aiomqtt.Client) -> None:
        for d in self.devices.values():
            if d.meta is not None:
                await self.pub(c, f"{d.id}/meta", d.meta, retain=True)
            await self.pub(c, f"{d.id}/availability", "online", retain=True)

    def step(self, sim_t: float, now: float) -> list[tuple[str, dict[str, Any]]]:
        """The states due now, by device ID."""
        out = []
        for d in self.devices.values():
            if now - d.last_report < self.period:
                continue
            if d.id == "shed":
                t, h = self.env.indoor(sim_t)
                d.state.update({"temperature": round(t - 3, 2), "humidity": round(h, 2)})
            elif d.id == "cellar":
                t, _ = self.env.outdoor(sim_t)
                d.state.update({"temperature": round(8 + (t - 10) / 4, 2)})
            else:
                day = (sim_t % 86400) / 86400
                d.state.update({"level": round(60 + 30 * math.sin(2 * math.pi * day), 1)})
            d.last_report = now
            out.append((d.id, dict(d.state)))
        return out

    async def report(self, c: aiomqtt.Client, sim_t: float, now: float) -> None:
        for device_id, state in self.step(sim_t, now):
            await self.pub(c, f"{device_id}/state", state)

    def set_topic(self, topic: str) -> str | None:
        """The device ID a ``<base>/<id>/set`` topic names, or None for any other topic."""
        rest = topic.removeprefix(self.base + "/")
        device_id, sep, kind = rest.partition("/")
        if rest == topic or not sep or kind != "set" or device_id not in self.devices:
            return None
        return device_id

    async def on_set(self, c: aiomqtt.Client, device_id: str, payload: Any) -> None:
        """Apply a valid ``interval`` to the tank and report it at once."""
        d = self.devices[device_id]
        if d.id != "tank" or not isinstance(payload, dict):
            return
        value = payload.get("interval")
        if (
            isinstance(value, int | float)
            and not isinstance(value, bool)
            and INTERVAL["value_min"] <= value <= INTERVAL["value_max"]
        ):
            d.state["interval"] = value
            await self.pub(c, f"{d.id}/state", d.state)
