# SPDX-License-Identifier: Apache-2.0
"""``sensable_sim run`` publishes simulated traffic; ``sensable_sim ctl`` injects faults."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import aiomqtt

from .generic import GenericSim
from .sim import (
    MODELS,
    Environment,
    SimDevice,
    bridge_devices,
    bridge_info,
    make_device,
    parse_devices,
    step,
)

log = logging.getLogger("sensable_sim")
CONTROL_TOPIC = "sensable-sim/control"
DEFAULT_DEVICES = (
    "greenhouse_th:SNZB-02WD:indoor,outdoor_th:SNZB-02WD:outdoor,greenhouse_plug:3RSP02028BZ"
)


def _nulled(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {k: _nulled(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_nulled(v) for v in value]
    return value


def z2m_json(payload: Any) -> str:
    """JSON with a non-finite number written as null, as Zigbee2MQTT's dist/util/stringify.js."""
    return json.dumps(_nulled(payload), allow_nan=False)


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
        self,
        devices: list[SimDevice],
        base: str,
        speed: float,
        tick: float,
        channel: int,
        generic_base: str = "sensable",
    ) -> None:
        self.devices = {d.name: d for d in devices}
        self.base = base
        self.speed = speed
        self.tick = tick
        self.channel = channel
        self.env = Environment()
        self.generic = GenericSim(generic_base, self.env)
        self.start = time.time()
        self.permit_join_end: int | None = None  # epoch ms
        self._permit_timer: asyncio.TimerHandle | None = None
        self._joined = 0
        self.interview_s = 2.0
        self.update_s = 6.0
        self._updates: set[asyncio.Task[None]] = set()

    def sim_time(self, now: float) -> float:
        return self.start + (now - self.start) * self.speed

    async def pub(self, c: aiomqtt.Client, topic: str, payload: Any, retain: bool = False) -> None:
        await c.publish(f"{self.base}/{topic}", z2m_json(payload), qos=1, retain=retain)

    async def clear(self, c: aiomqtt.Client, topic: str) -> None:
        """Delete a retained message: a zero-byte payload, which `pub` cannot send."""
        await c.publish(f"{self.base}/{topic}", b"", qos=1, retain=True)

    async def announce(self, c: aiomqtt.Client) -> None:
        await self.pub(c, "bridge/state", {"state": "online"}, retain=True)
        await self.pub_info(c)
        await self.pub_devices(c)
        for d in self.devices.values():
            await self.pub(
                c,
                f"{d.name}/availability",
                {"state": "online" if d.online else "offline"},
                retain=True,
            )
        await self.generic.announce(c)

    async def pub_info(self, c: aiomqtt.Client) -> None:
        info = bridge_info(self.channel, self.base, self.permit_join_end)
        await self.pub(c, "bridge/info", info, retain=True)

    async def pub_devices(self, c: aiomqtt.Client) -> None:
        await self.pub(
            c, "bridge/devices", bridge_devices(list(self.devices.values())), retain=True
        )

    def resolve(self, key: str) -> SimDevice | None:
        return self.devices.get(key) or next(
            (d for d in self.devices.values() if d.ieee == key), None
        )

    async def on_request(self, c: aiomqtt.Client, req: str, body: dict[str, Any]) -> None:
        """Emulate Zigbee2MQTT's permit_join and device/remove, rename, interview, configure and
        ota_update bridge requests."""
        if req == "device/ota_update/update":
            d = self._ota_device(body)
            if d is not None:
                # In a task of its own, as Zigbee2MQTT answers only once the update is installed.
                task = asyncio.create_task(self.ota_update(c, d, body))
                self._updates.add(task)
                task.add_done_callback(self._updates.discard)
                return
        try:
            data = await self.handle_request(c, req, body)
            resp: dict[str, Any] = {"data": data, "status": "ok"}
        except ValueError as exc:
            resp = {"data": {}, "status": "error", "error": str(exc)}
        if "transaction" in body:
            resp["transaction"] = body["transaction"]
        await self.pub(c, f"bridge/response/{req}", resp)

    async def handle_request(
        self, c: aiomqtt.Client, req: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        if req == "permit_join":
            if "time" not in body:
                raise ValueError("Invalid payload")
            secs = int(body["time"])
            if secs > 254:
                raise ValueError("Cannot permit join for more than 254 seconds.")
            data: dict[str, Any] = {"time": secs}
            if body.get("device"):
                d = self.resolve(body["device"])
                if d is None:
                    raise ValueError(f"Device '{body['device']}' does not exist")
                data["device"] = d.name
            if self._permit_timer:
                self._permit_timer.cancel()
                self._permit_timer = None
            if secs > 0:
                self.permit_join_end = int((time.time() + secs) * 1000)
                loop = asyncio.get_running_loop()
                self._permit_timer = loop.call_later(
                    secs, lambda: asyncio.ensure_future(self.close_join(c))
                )
            else:
                self.permit_join_end = None
            await self.pub_info(c)
            return data
        if req == "device/remove":
            key, force = body.get("id"), bool(body.get("force"))
            data = {"id": key, "block": False, "force": force}
            d = self.resolve(key) if isinstance(key, str) else None
            if d is None:
                raise ValueError(f"Device '{key}' does not exist")
            if not d.online and not force:
                raise ValueError(f"Failed to remove {key} (Error: AREQ - ZDO - mgmtLeaveRsp)")
            del self.devices[d.name]
            if not force:
                leave = {"ieee_address": d.ieee, "friendly_name": d.name}
                await self.pub(c, "bridge/event", {"type": "device_leave", "data": leave})
            await self.pub_devices(c)
            return data
        if req == "device/rename":
            return await self.rename(c, body)
        if req in ("device/ota_update/check", "device/ota_update/update"):
            key = body.get("id")
            found = self.resolve(key) if isinstance(key, str) else None
            if found is None:
                raise ValueError(f"Device '{key}' does not exist")
            if not found.online:
                raise ValueError("Device didn't respond to OTA request")
            update = found.state.get("update") or {}
            return {"id": key, "update_available": update.get("state") == "available"}
        if req in ("device/interview", "device/configure"):
            key = body.get("id")
            d = self.resolve(key) if isinstance(key, str) else None
            if d is None:
                raise ValueError(f"Device '{key}' does not exist")
            if req == "device/interview":
                await self.interview(c, d)
                await self.pub_devices(c)
            elif not d.online:
                raise ValueError("Failed to configure (device did not respond)")
            return {"id": key}
        raise ValueError(f"Unknown request '{req}'")

    def _ota_device(self, body: dict[str, Any]) -> SimDevice | None:
        """The online device an OTA request names, when there is one."""
        key = body.get("id")
        d = self.resolve(key) if isinstance(key, str) else None
        return d if d is not None and d.online else None

    async def ota_update(self, c: aiomqtt.Client, d: SimDevice, body: dict[str, Any]) -> None:
        """Install the waiting version: report progress in steps over ``update_s``, then the new
        version, then answer."""
        update = d.state.get("update") or {}
        installed = update.get("installed_version", 1)
        latest = update.get("latest_version", installed)
        steps = 5
        for i in range(steps):
            progress = round(100 * i / steps, 2)
            remaining = round(self.update_s * (steps - i) / steps)
            d.state["update"] = {"state": "updating", "progress": progress, "remaining": remaining}
            await self.pub(c, d.name, dict(d.state))
            await asyncio.sleep(self.update_s / steps)
        d.state["update"] = {"state": "idle", "installed_version": latest}
        await self.pub(c, d.name, dict(d.state))
        d.last_reported = dict(d.state)
        resp: dict[str, Any] = {
            "data": {
                "id": body["id"],
                "from": {"file_version": installed},
                "to": {"file_version": latest},
            },
            "status": "ok",
        }
        if "transaction" in body:
            resp["transaction"] = body["transaction"]
        await self.pub(c, "bridge/response/device/ota_update/update", resp)

    async def interview(self, c: aiomqtt.Client, d: SimDevice) -> None:
        """An interview's events, as Zigbee2MQTT 2.14.3 sends them for a join and for
        `device/interview`. Runs inline, holding up other requests."""
        ident = {"friendly_name": d.name, "ieee_address": d.ieee}
        await self.pub(
            c, "bridge/event", {"type": "device_interview", "data": {**ident, "status": "started"}}
        )
        if not d.online:
            failed = {**ident, "status": "failed"}
            await self.pub(c, "bridge/event", {"type": "device_interview", "data": failed})
            raise ValueError(
                f"Interview of '{d.name}' ({d.ieee}) failed: Error: device did not respond"
            )
        await asyncio.sleep(self.interview_s)
        done = {
            **ident,
            "status": "successful",
            "supported": True,
            "definition": {k: d.spec["definition"][k] for k in ("model", "vendor", "description")},
        }
        await self.pub(c, "bridge/event", {"type": "device_interview", "data": done})

    async def rename(self, c: aiomqtt.Client, body: dict[str, Any]) -> dict[str, Any]:
        """Zigbee2MQTT 2.14.3's rename, as ADR-0016's Context records it."""
        key = body.get("from")
        to = str(body.get("to", "")).strip()
        d = self.resolve(key) if isinstance(key, str) else None
        if d is None:
            raise ValueError(f"Device '{key}' does not exist")
        if not to:
            raise ValueError("friendly_name must be at least 1 char long")
        if to.startswith("/") or to.endswith("/"):
            raise ValueError("friendly_name is not allowed to start or end with /")
        if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in to):
            raise ValueError("friendly_name is not allowed to contain control char")
        if re.search(r"/\d*$", to):
            raise ValueError('Friendly name cannot end with a "/DIGIT" string')
        if "+" in to or "#" in to:
            raise ValueError(f"MQTT wildcard (+ and #) not allowed in friendly_name ('{to}')")
        if any(to in (o.name, o.ieee) for o in self.devices.values()):
            raise ValueError(f"friendly_name '{to}' is already in use")
        old = d.name
        await self.clear(c, old)
        await self.clear(c, f"{old}/availability")
        d.name = to
        self.devices = {o.name: o for o in self.devices.values()}
        await self.pub_devices(c)
        if d.last_reported:
            await self.pub(c, to, d.last_reported)
        state = "online" if d.online else "offline"
        await self.pub(c, f"{to}/availability", {"state": state}, retain=True)
        return {"from": old, "to": to, "homeassistant_rename": False}

    async def close_join(self, c: aiomqtt.Client) -> None:
        self.permit_join_end = None
        self._permit_timer = None
        await self.pub_info(c)

    async def join(self, c: aiomqtt.Client, seed: str, model: str) -> None:
        """A new device joins and is interviewed, if permit join is open.

        Named by its IEEE address, as Zigbee2MQTT names a joined device; `seed` only seeds it.
        """
        if self.permit_join_end is None or model not in MODELS:
            log.warning("join %s %s refused (permit join closed or bad model)", seed, model)
            return
        self._joined += 1
        d = make_device(seed, model, "indoor", 0x100 + self._joined)
        d.name = d.ieee
        ident = {"friendly_name": d.ieee, "ieee_address": d.ieee}
        await self.pub(c, "bridge/event", {"type": "device_joined", "data": ident})
        await self.interview(c, d)
        self.devices[d.name] = d
        await self.pub_devices(c)
        await self.pub(c, f"{d.name}/availability", {"state": "online"}, retain=True)

    async def control(self, c: aiomqtt.Client, msg: dict[str, Any]) -> None:
        action, name = msg.get("action"), msg.get("device")
        if action == "join":
            await self.join(c, name or "", msg.get("property") or "")
            return
        d = self.resolve(name or "")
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
        elif action == "switch":
            # The device's own button: flip `state` and report it, as `on_set` would.
            if not d.online or d.state.get("state") not in ("ON", "OFF"):
                return
            d.state["state"] = "OFF" if d.state["state"] == "ON" else "ON"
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
        for prop, value in payload.items():
            if d.apply(prop, value):
                d.last_report = -1e9

    async def loop(self, c: aiomqtt.Client) -> None:
        last = time.time()
        while True:
            now = time.time()
            dt, last = now - last, now
            # A copy: join and remove change the dict while a publish is awaited.
            for d in list(self.devices.values()):
                if not d.reporting:
                    continue
                payload = step(d, self.env, self.sim_time(now), now, dt)
                if payload is not None:
                    await self.pub(c, d.name, payload)
            await self.generic.report(c, self.sim_time(now), now)
            await asyncio.sleep(self.tick)

    async def run(self) -> None:
        backoff = 1.0
        while True:
            try:
                async with _client("sensable_sim") as c:
                    await c.subscribe(CONTROL_TOPIC, qos=1)
                    await c.subscribe(f"{self.base}/+/set", qos=1)
                    await c.subscribe(f"{self.base}/bridge/request/#", qos=1)
                    await c.subscribe(f"{self.generic.base}/+/set", qos=1)
                    await self.announce(c)
                    log.info("simulating %s", ", ".join(self.devices))
                    backoff = 1.0
                    async with asyncio.TaskGroup() as tg:
                        tg.create_task(self.loop(c))
                        tg.create_task(self.serve(c))
            except* aiomqtt.MqttError as group:
                log.warning("mqtt error: %s; retry in %.0fs", group.exceptions[0], backoff)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 30)

    async def serve(self, c: aiomqtt.Client) -> None:
        """Answers the control topic, bridge requests, `<name>/set` and the generic devices'
        `<base>/<id>/set`."""
        req_prefix = f"{self.base}/bridge/request/"
        async for m in c.messages:
            try:
                body = json.loads(m.payload or b"{}")
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            topic = str(m.topic)
            if topic == CONTROL_TOPIC:
                await self.control(c, body)
            elif topic.startswith(req_prefix) and isinstance(body, dict):
                await self.on_request(c, topic[len(req_prefix) :], body)
            elif (generic := self.generic.set_topic(topic)) is not None:
                await self.generic.on_set(c, generic, body)
            elif topic.endswith("/set"):
                name = topic[len(self.base) + 1 : -len("/set")]
                await self.on_set(c, name, body)


async def send_control(msg: dict[str, Any]) -> None:
    async with _client("sensable_sim-ctl") as c:
        await c.publish(CONTROL_TOPIC, json.dumps(msg), qos=1)


def _finite(text: str) -> float:
    """A VALUE for `ctl set`, refused unless finite: `Simulator.pub` would publish it as null."""
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(v):
        raise argparse.ArgumentTypeError(f"must be a finite number: {text!r}")
    return v


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format='{"ts":"%(asctime)s","level":"%(levelname)s","msg":"%(message)s"}',
    )
    p = argparse.ArgumentParser(prog="sensable_sim")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("run", help="publish simulated traffic (default)")
    ctl = sub.add_parser("ctl", help="inject a condition into a running simulator")
    ctl.add_argument(
        "action",
        choices=["offline", "online", "stale", "resume", "set", "clear", "switch", "join"],
    )
    ctl.add_argument(
        "device",
        help="a device's friendly name or IEEE address; for 'join': a seed for the new "
        "device's IEEE address, which Zigbee2MQTT names it by",
    )
    ctl.add_argument(
        "property",
        nargs="?",
        help="for 'set': e.g. temperature, humidity, battery; for 'join': a model, e.g. SNZB-02WD",
    )
    ctl.add_argument("value", nargs="?", type=_finite)
    a = p.parse_args(argv)
    if a.cmd == "ctl":
        if a.action == "set" and (a.property is None or a.value is None):
            p.error("set needs PROPERTY VALUE, e.g. `set greenhouse_th temperature 2`")
        if a.action == "join" and a.property not in MODELS:
            p.error(f"join needs a MODEL, one of {', '.join(MODELS)}")
        asyncio.run(
            send_control(
                {"action": a.action, "device": a.device, "property": a.property, "value": a.value}
            )
        )
        return 0
    devices = parse_devices(os.environ.get("SENSABLE_SIM_DEVICES", DEFAULT_DEVICES))
    sim = Simulator(
        devices,
        os.environ.get("MQTT_BASE_TOPIC", "zigbee2mqtt"),
        float(os.environ.get("SENSABLE_SIM_SPEED", "1")),
        float(os.environ.get("SENSABLE_SIM_TICK", "5")),
        int(os.environ.get("SENSABLE_SIM_CHANNEL", "25")),
        os.environ.get("SENSABLE_SIM_GENERIC_BASE_TOPIC", "sensable"),
    )
    try:
        asyncio.run(sim.run())
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
