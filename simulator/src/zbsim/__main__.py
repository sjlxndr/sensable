# SPDX-License-Identifier: Apache-2.0
"""``zbsim run`` publishes simulated traffic; ``zbsim ctl`` injects faults."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any

import aiomqtt

from .sim import Environment, SimDevice, bridge_devices, bridge_info, parse_devices, step

log = logging.getLogger("zbsim")
CONTROL_TOPIC = "zbsim/control"
DEFAULT_DEVICES = (
    "greenhouse_th:SNZB-02WD:indoor,outdoor_th:SNZB-02WD:outdoor,greenhouse_plug:3RSP02028BZ"
)


def _client(identifier: str) -> aiomqtt.Client:
    pw_file = os.environ.get("MQTT_PASSWORD_FILE")
    password = Path(pw_file).read_text().strip() if pw_file else os.environ.get("MQTT_PASSWORD")
    base = os.environ.get("MQTT_BASE_TOPIC", "zigbee2mqtt")
    return aiomqtt.Client(
        hostname=os.environ.get("MQTT_HOST", "mosquitto"),
        port=int(os.environ.get("MQTT_PORT", "1883")),
        username=os.environ.get("MQTT_USERNAME", "simulator"),
        password=password,
        identifier=identifier,
        will=aiomqtt.Will(f"{base}/bridge/state", json.dumps({"state": "offline"}), 1, True),
    )


class Simulator:
    def __init__(
        self, devices: list[SimDevice], base: str, speed: float, tick: float, channel: int
    ) -> None:
        self.devices = {d.name: d for d in devices}
        self.base = base
        self.speed = speed
        self.tick = tick
        self.channel = channel
        self.env = Environment()
        self.start = time.time()

    def sim_time(self, now: float) -> float:
        return self.start + (now - self.start) * self.speed

    async def pub(self, c: aiomqtt.Client, topic: str, payload: Any, retain: bool = False) -> None:
        await c.publish(f"{self.base}/{topic}", json.dumps(payload), qos=1, retain=retain)

    async def announce(self, c: aiomqtt.Client) -> None:
        await self.pub(c, "bridge/state", {"state": "online"}, retain=True)
        await self.pub(c, "bridge/info", bridge_info(self.channel, self.base), retain=True)
        await self.pub(
            c, "bridge/devices", bridge_devices(list(self.devices.values())), retain=True
        )
        for d in self.devices.values():
            await self.pub(
                c,
                f"{d.name}/availability",
                {"state": "online" if d.online else "offline"},
                retain=True,
            )

    async def control(self, c: aiomqtt.Client, msg: dict[str, Any]) -> None:
        action, name = msg.get("action"), msg.get("device")
        d = self.devices.get(name or "")
        if d is None:
            log.warning("unknown device %s", name)
            return
        value = msg.get("value")
        log.info("control %s %s %s", action, name, value)
        if action in ("offline", "online"):
            d.online = action == "online"
            d.reporting = d.online
            await self.pub(c, f"{d.name}/availability", {"state": action}, retain=True)
        elif action == "stale":
            d.reporting = False  # silent but not marked offline: exercises stale detection
        elif action == "resume":
            d.reporting = True
        elif action == "set":
            prop = msg.get("property")
            if prop is None or value is None:
                return
            d.override[prop] = float(value)
            d.last_report = -1e9  # report immediately
        elif action == "clear":
            d.override.clear()
            d.last_report = -1e9

    async def on_set(self, c: aiomqtt.Client, name: str, payload: dict[str, Any]) -> None:
        """Emulate Z2M handling `<name>/set`: apply, then publish the new state."""
        d = self.devices.get(name)
        if d is None or not d.online:
            return
        if "state" in payload and d.model == "3RSP02028BZ":
            new = payload["state"]
            if new == "TOGGLE":
                new = "OFF" if d.state.get("state") == "ON" else "ON"
            if new in ("ON", "OFF"):
                d.state["state"] = new
                d.last_report = -1e9

    async def loop(self, c: aiomqtt.Client) -> None:
        last = time.time()
        while True:
            now = time.time()
            dt, last = now - last, now
            for d in self.devices.values():
                if not d.reporting:
                    continue
                payload = step(d, self.env, self.sim_time(now), now, dt)
                if payload is not None:
                    await self.pub(c, d.name, payload)
            await asyncio.sleep(self.tick)

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with _client("zbsim") as c:
                    await c.subscribe(CONTROL_TOPIC, qos=1)
                    await c.subscribe(f"{self.base}/+/set", qos=1)
                    await self.announce(c)
                    log.info("simulating %s", ", ".join(self.devices))
                    backoff = 1.0
                    task = asyncio.create_task(self.loop(c))
                    try:
                        async for m in c.messages:
                            try:
                                body = json.loads(m.payload or b"{}")
                            except (json.JSONDecodeError, UnicodeDecodeError):
                                continue
                            topic = str(m.topic)
                            if topic == CONTROL_TOPIC:
                                await self.control(c, body)
                            elif topic.endswith("/set"):
                                name = topic[len(self.base) + 1 : -len("/set")]
                                await self.on_set(c, name, body)
                    finally:
                        task.cancel()
            except aiomqtt.MqttError as exc:
                log.warning("mqtt error: %s; retry in %.0fs", exc, backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)


async def send_control(msg: dict[str, Any]) -> None:
    async with _client("zbsim-ctl") as c:
        await c.publish(CONTROL_TOPIC, json.dumps(msg), qos=1)


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}',
    )
    p = argparse.ArgumentParser(prog="zbsim")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="publish simulated traffic (default)")
    ctl = sub.add_parser("ctl", help="inject a condition into a running simulator")
    ctl.add_argument("action", choices=["offline", "online", "stale", "resume", "set", "clear"])
    ctl.add_argument("device")
    ctl.add_argument("property", nargs="?", help="for 'set': e.g. temperature, humidity, battery")
    ctl.add_argument("value", nargs="?", type=float)
    a = p.parse_args(argv)
    if a.cmd == "ctl":
        if a.action == "set" and (a.property is None or a.value is None):
            p.error("set needs PROPERTY VALUE, e.g. `set greenhouse_th temperature 2`")
        asyncio.run(
            send_control(
                {"action": a.action, "device": a.device, "property": a.property, "value": a.value}
            )
        )
        return 0
    devices = parse_devices(os.environ.get("ZBSIM_DEVICES", DEFAULT_DEVICES))
    sim = Simulator(
        devices,
        os.environ.get("MQTT_BASE_TOPIC", "zigbee2mqtt"),
        float(os.environ.get("ZBSIM_SPEED", "1")),
        float(os.environ.get("ZBSIM_TICK", "5")),
        int(os.environ.get("ZBSIM_CHANNEL", "25")),
    )
    try:
        asyncio.run(sim.run())
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
