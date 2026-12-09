# SPDX-License-Identifier: Apache-2.0
"""Simulation model: devices, environment and Z2M reporting behavior."""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

MODELS: dict[str, dict[str, Any]] = json.loads(
    resources.files("sensable_sim").joinpath("models.json").read_text(encoding="utf-8")
)

# SNZB-02WD reporting config from zigbee-herdsman-converters: temperature change 0.2 °C,
# humidity change 1 %, min interval 5 s, max interval (heartbeat) 3600 s.
TEMP_CHANGE = 0.2
HUM_CHANGE = 1.0
MIN_INTERVAL = 5.0
HEARTBEAT = 3600.0


@dataclass
class SimDevice:
    name: str
    model: str
    profile: str = "indoor"
    ieee: str = ""
    nwk: int = 0
    online: bool = True
    reporting: bool = True
    override: dict[str, float] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)
    last_report: float = -1e9
    last_reported: dict[str, Any] = field(default_factory=dict)

    @property
    def spec(self) -> dict[str, Any]:
        return MODELS[self.model]

    @property
    def is_router(self) -> bool:
        return self.spec["type"] == "Router"

    def config(self) -> dict[str, dict[str, Any]]:
        """The model's writable config exposes, by property."""
        out = {}
        for e in self.spec["definition"]["exposes"]:
            for x in [e, *e.get("features", [])]:
                if x.get("category") == "config" and x.get("access", 0) & 2 and "property" in x:
                    out[x["property"]] = x
        return out

    def apply(self, prop: str, value: Any) -> bool:
        """Set a writable config property, as the device would; False for a value it refuses."""
        e = self.config().get(prop)
        if e is None:
            return False
        if e["type"] == "enum":
            ok = value in e.get("values", [])
        elif e["type"] == "binary":
            ok = value in (e.get("value_on"), e.get("value_off"))
        elif e["type"] == "numeric":
            ok = (
                isinstance(value, int | float)
                and not isinstance(value, bool)
                and e.get("value_min", value) <= value <= e.get("value_max", value)
            )
        else:
            ok = False
        if ok:
            self.state[prop] = value
        return ok


def make_device(name: str, model: str, profile: str, i: int) -> SimDevice:
    if model not in MODELS:
        raise ValueError(f"bad model {model!r}; models: {', '.join(MODELS)}")
    d = SimDevice(name=name, model=model, profile=profile)
    if d.spec["definition"].get("supports_ota"):
        # The plug has an update waiting; everything else is up to date
        # (docs/specs/firmware-updates.md, Behavior 23).
        if model == "3RSP02028BZ":
            d.state["update"] = {"state": "available", "installed_version": 1, "latest_version": 2}
        else:
            d.state["update"] = {"state": "idle", "installed_version": 1}
    # Deterministic fake IEEE addresses so restarts keep the same device identity.
    d.ieee = f"0x00158d00{(0xA000 + i):04x}{sum(map(ord, d.name)) & 0xFFFF:04x}"
    d.nwk = 0x1000 + i
    return d


def parse_devices(spec: str) -> list[SimDevice]:
    out = []
    for i, item in enumerate(x.strip() for x in spec.split(",") if x.strip()):
        parts = item.split(":")
        if len(parts) < 2 or parts[1] not in MODELS:
            raise ValueError(f"bad device {item!r}; models: {', '.join(MODELS)}")
        out.append(make_device(parts[0], parts[1], parts[2] if len(parts) > 2 else "indoor", i))
    return out


def bridge_devices(devs: list[SimDevice]) -> list[dict[str, Any]]:
    coord = {
        "ieee_address": "0x00124b00a1b2c3d4",
        "type": "Coordinator",
        "network_address": 0,
        "supported": True,
        "friendly_name": "Coordinator",
        "disabled": False,
        "definition": None,
        "power_source": None,
        "interview_completed": True,
        "interviewing": False,
        "interview_state": "SUCCESSFUL",
        "endpoints": {},
    }
    out = [coord]
    for d in devs:
        s = d.spec
        out.append(
            {
                "ieee_address": d.ieee,
                "type": s["type"],
                "network_address": d.nwk,
                "supported": True,
                "friendly_name": d.name,
                "disabled": False,
                "description": None,
                "definition": s["definition"],
                "power_source": s["power_source"],
                "model_id": s["model_id"],
                "manufacturer": s["manufacturer"],
                "interview_completed": True,
                "interviewing": False,
                "interview_state": "SUCCESSFUL",
                "software_build_id": "1.0.0",
                "date_code": "20250101",
                "endpoints": {},
            }
        )
    return out


def bridge_info(
    channel: int, base_topic: str, permit_join_end: int | None = None
) -> dict[str, Any]:
    """``permit_join_end`` is epoch milliseconds, as zigbee-herdsman reports it."""
    return {
        "version": "2.14.3-sim",
        "commit": "simulator",
        "coordinator": {
            "ieee_address": "0x00124b00a1b2c3d4",
            "type": "EmberZNet",
            "meta": {"simulated": True},
        },
        "network": {"channel": channel, "pan_id": 6754, "extended_pan_id": "0xdddddddddddddddd"},
        "log_level": "info",
        "permit_join": permit_join_end is not None,
        "permit_join_end": permit_join_end,
        "restart_required": False,
        "config": {"mqtt": {"base_topic": base_topic}, "advanced": {"channel": channel}},
    }


class Environment:
    """Plausible weather: daily sine + slow random walk; greenhouse adds solar gain."""

    def __init__(self, seed: int | None = None) -> None:
        self.rng = random.Random(seed)
        self.drift = 0.0

    def outdoor(self, t: float) -> tuple[float, float]:
        day = (t % 86400) / 86400
        self.drift = max(-4, min(4, self.drift + self.rng.gauss(0, 0.02)))
        temp = 10 + 7 * math.sin(2 * math.pi * (day - 0.375)) + self.drift  # min ~6:00, max ~15:00
        hum = 70 - 2.2 * (temp - 10) + self.rng.gauss(0, 0.4)
        return temp, max(5.0, min(100.0, hum))

    def indoor(self, t: float) -> tuple[float, float]:
        o_temp, o_hum = self.outdoor(t)
        day = (t % 86400) / 86400
        sun = max(0.0, math.sin(2 * math.pi * (day - 0.25)))  # 06:00-18:00
        temp = o_temp + 2 + 12 * sun
        hum = min(100.0, o_hum + 12 - 1.5 * (temp - o_temp))
        return temp, max(5.0, hum)


def lqi(rng: random.Random, profile: str) -> int:
    base = 150 if profile == "indoor" else 110
    return max(0, min(255, int(rng.gauss(base, 12))))


def step(
    d: SimDevice, env: Environment, sim_t: float, now: float, dt: float
) -> dict[str, Any] | None:
    """Advance one device; return a full Z2M state payload if it would report now."""
    rng = env.rng
    if d.model == "SNZB-02WD":
        t, h = env.indoor(sim_t) if d.profile == "indoor" else env.outdoor(sim_t)
        t = d.override.get("temperature", t) + rng.gauss(0, 0.03)
        h = d.override.get("humidity", h) + rng.gauss(0, 0.1)
        battery = d.override.get("battery", d.state.get("battery", 100))
        d.state.update(
            {
                "temperature": round(t, 2),
                "humidity": round(h, 2),
                "battery": int(battery),
                "voltage": int(2400 + 7 * battery),
                "temperature_units": d.state.get("temperature_units", "celsius"),
                "temperature_calibration": d.state.get("temperature_calibration", 0),
                "humidity_calibration": d.state.get("humidity_calibration", 0),
                "linkquality": lqi(rng, d.profile),
            }
        )
        if now - d.last_report < MIN_INTERVAL:
            return None
        lt, lh = d.last_reported.get("temperature"), d.last_reported.get("humidity")
        changed = (
            lt is None
            or abs(d.state["temperature"] - lt) >= TEMP_CHANGE
            or abs(d.state["humidity"] - (lh or 0)) >= HUM_CHANGE
            or d.state["battery"] != d.last_reported.get("battery")
        )
        if not changed and now - d.last_report < HEARTBEAT:
            return None
    elif d.model == "3RSP02028BZ":
        on = d.state.get("state", "ON") == "ON"
        load = d.override.get("power", 45.0)
        power = round(load + rng.gauss(0, 0.4), 1) if on else 0.0
        energy = d.state.get("energy", 0.0) + power * dt / 3.6e6  # W·s → kWh
        d.state.update(
            {
                "state": "ON" if on else "OFF",
                "power_on_behavior": d.state.get("power_on_behavior", "previous"),
                "power": power,
                "voltage": round(120.5 + rng.gauss(0, 0.4), 1),
                "current": round(power / 120.5, 3),
                "energy": round(energy, 3),
                "ac_frequency": 60,
                "power_factor": 0.96 if on else 0,
                "led_brightness": d.state.get("led_brightness", 100),
                "linkquality": lqi(rng, d.profile),
            }
        )
        if now - d.last_report < MIN_INTERVAL:
            return None
        # Reports on >= 1 W change (activePower change 10, divisor 10), else every 5 min.
        prev_power = d.last_reported.get("power")
        changed = prev_power is None or abs(power - prev_power) >= 1
        if (
            not changed
            and d.last_reported.get("state") == d.state["state"]
            and (now - d.last_report < 300)
        ):
            return None
    else:  # pragma: no cover - parse_devices guards this
        return None
    d.last_report = now
    d.last_reported = dict(d.state)
    return dict(d.state)
