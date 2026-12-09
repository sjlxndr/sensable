# SPDX-License-Identifier: Apache-2.0
"""Rules that set a device's on/off property from sensor readings.

Spec: docs/specs/automations.md. Rules act while their condition holds; each output names the
value that wins when its rules disagree and a fallback for when a sensor goes quiet; a hand
switch pauses an output for a while, and a command from the app ends the pause.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from .remote import setting_type
from .storage.repo import utcnow

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .commands import CommandTracker
    from .connections import Transports
    from .device_settings import DeviceSettings
    from .features import Features
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

OnOff = Literal["on", "off"]
Reason = Literal["rule", "fallback", "winner", "idle", "paused", "control_off"]
TICK = 30.0


@dataclass(eq=False)
class Rule:
    id: int
    sensor: str
    property: str
    op: Literal["below", "above"]
    value: float
    hold: int
    set: OnOff
    since: datetime | None = None  # the first reading past the value, while they stay past it

    def past(self, v: float) -> bool:
        return v < self.value if self.op == "below" else v > self.value

    def out(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "sensor": self.sensor,
            "property": self.property,
            "op": self.op,
            "value": self.value,
            "hold": self.hold,
            "set": self.set,
        }


@dataclass(frozen=True)
class Status:
    reason: Reason
    value: OnOff | None = None
    rule: int | None = None
    sensor: str | None = None


@dataclass(eq=False)
class Output:
    device: str
    property: str
    winner: OnOff
    fallback: OnOff
    pause_for: int
    paused_until: datetime | None
    rules: list[Rule]
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Evaluate once more, at this time, when the evaluation holding the lock ends.
    again: datetime | None = None
    # Serializes the pause's writes, so they commit in the order memory changed.
    writes: asyncio.Lock = field(default_factory=asyncio.Lock)
    deleted: bool = False
    tried: Any = None  # the raw value sent since the device last reported
    unwritten: bool = False  # a pause set in memory and not yet stored
    status: Status | None = None
    since: datetime | None = None  # when the status last changed
    published: tuple[Status | None, datetime | None] | None = None

    def out(self) -> dict[str, Any]:
        status = self.status or Status("idle")
        return {
            "property": self.property,
            "winner": self.winner,
            "fallback": self.fallback,
            "pause_for": self.pause_for,
            "paused_until": self.paused_until.isoformat() if self.paused_until else None,
            "rules": [r.out() for r in self.rules],
            "status": {
                "reason": status.reason,
                "value": status.value,
                "rule": status.rule,
                "sensor": status.sensor,
                "since": self.since.isoformat() if self.since else None,
            },
        }


def raw_value(dev: Device, prop: str, value: OnOff) -> Any:
    spec = dev.properties[prop]
    return spec.value_on if value == "on" else spec.value_off


def can_be_output(dev: Device, prop: str, is_setting: bool) -> bool:
    """A writable binary property with both values, not a setting on the device (Terms)."""
    spec = dev.properties.get(prop)
    return (
        spec is not None
        and spec.type == "binary"
        and spec.writable
        and spec.value_on is not None
        and spec.value_off is not None
        and not is_setting
    )


class Automations:
    def __init__(
        self,
        registry: Registry,
        settings: DeviceSettings,
        storage: Storage,
        bus: Bus,
        alerts: AlertEngine,
        features: Features,
        transports: Transports,
        commands: CommandTracker,
    ) -> None:
        self.registry = registry
        self.settings = settings
        self.storage = storage
        self.bus = bus
        self.alerts = alerts
        self.features = features
        self.transports = transports
        self.commands = commands
        self.outputs: dict[tuple[str, str], Output] = {}
        self._awaiting: set[str] = set()  # quiet until their next real report
        self._seen: set[str] = set()  # devices that have reported since startup

    # ------------------------------------------------------------------ lifecycle
    async def load(self) -> None:
        outs, rules = await self.storage.load_automations()
        by_key: dict[tuple[str, str], list[Rule]] = {}
        for r in rules:
            by_key.setdefault((r["device_id"], r["property"]), []).append(
                Rule(
                    r["id"],
                    r["sensor_id"],
                    r["sensor_property"],
                    r["op"],
                    r["value"],
                    r["hold"],
                    r["set"],
                )
            )
        self.outputs = {
            (o["device_id"], o["property"]): Output(
                o["device_id"],
                o["property"],
                o["winner"],
                o["fallback"],
                o["pause_for"],
                o["paused_until"],
                by_key.get((o["device_id"], o["property"]), []),
            )
            for o in outs
        }

    async def run(self, interval: float = TICK) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.tick()
            except Exception:
                log.exception("automation tick failed")

    async def tick(self, now: datetime | None = None) -> None:
        now = now or utcnow()
        for out in list(self.outputs.values()):
            await self._write_pause(out)
            await self.evaluate(out, now)

    # ------------------------------------------------------------------ managing
    def for_device(self, device: str) -> list[Output]:
        return sorted(
            (o for o in self.outputs.values() if o.device == device), key=lambda o: o.property
        )

    async def save(
        self,
        device: str,
        prop: str,
        winner: OnOff,
        fallback: OnOff,
        pause_for: int,
        rules: list[dict[str, Any]],
        actor: str,
        detail: dict[str, Any],
    ) -> Output:
        rows = [
            {
                "sensor_id": r["sensor"],
                "sensor_property": r["property"],
                "op": r["op"],
                "value": r["value"],
                "hold": r["hold"],
                "set": r["set"],
            }
            for r in rules
        ]
        ids = await self.storage.save_automation(
            {
                "device_id": device,
                "property": prop,
                "winner": winner,
                "fallback": fallback,
                "pause_for": pause_for,
            },
            rows,
            (actor, "automation.update", device, detail),
        )
        new = [
            Rule(i, r["sensor"], r["property"], r["op"], r["value"], r["hold"], r["set"])
            for i, r in zip(ids, rules, strict=True)
        ]
        out = self.outputs.get((device, prop))
        if out is None:
            out = Output(device, prop, winner, fallback, pause_for, None, new)
            self.outputs[(device, prop)] = out
        else:
            out.winner, out.fallback, out.pause_for, out.rules = winner, fallback, pause_for, new
        out.published = None  # one event for the save, below, not a second for its status
        await self.evaluate(out, utcnow())
        self.bus.publish("automation", {"device": device})
        return out

    async def delete(self, out: Output, actor: str) -> None:
        await self.storage.delete_automation(
            out.device, out.property, (actor, "automation.delete", out.device, None)
        )
        out.deleted = True  # an evaluation already under way sends nothing more
        del self.outputs[(out.device, out.property)]
        self.bus.publish("automation", {"device": out.device})

    async def resume(self, out: Output, actor: str) -> None:
        """End the output's pause, if it has one, and evaluate it."""
        async with out.writes:
            until = out.paused_until
            if until is None:
                return
            audit = (actor, "automation.resume", out.device, {"property": out.property})
            await self.storage.set_automation_pause(out.device, out.property, None, audit)
            if out.paused_until == until:  # a hand switch meanwhile keeps its own pause
                out.paused_until, out.unwritten = None, False
        await self.evaluate(out, utcnow())

    # ------------------------------------------------------------------ reports
    def before_report(
        self, dev: Device, payload: dict[str, Any], republish: bool, now: datetime
    ) -> None:
        """Decide a hand switch, before the tracker sees the report and before it is merged
        into the device's state (Behavior 6). Synchronous: nothing else runs in between."""
        if republish:
            return
        was_quiet = self._quiet(dev, now)
        for out in self.outputs.values():
            if out.device != dev.id:
                continue
            out.tried = None
            prop = out.property
            if (
                prop in payload
                and self.features.control
                and dev.id in self._seen
                and not was_quiet
                and prop in dev.state
                and payload[prop] != dev.state[prop]
                and not self.commands.asks_for(dev, prop, payload[prop])
            ):
                out.paused_until = now + timedelta(seconds=out.pause_for)
                out.unwritten = True
                self.commands.replace(dev.id, prop)
        self._seen.add(dev.id)
        self._awaiting.discard(dev.id)

    async def after_report(self, dev: Device, values: dict[str, float], now: datetime) -> None:
        """Last in a report's handling: hold progress, pauses to store, then evaluation."""
        for out in self.outputs.values():
            for rule in out.rules:
                if rule.sensor == dev.id and rule.property in values:
                    if rule.past(values[rule.property]):
                        rule.since = rule.since or now
                    else:
                        rule.since = None
        for out in self._touching(dev.id):
            await self._write_pause(out)
        for out in self._touching(dev.id):
            await self.evaluate(out, now)

    async def on_availability(self, dev: Device, state: str, now: datetime) -> None:
        if state == "offline":
            self._went_quiet(dev.id)
        for out in self._touching(dev.id):
            await self.evaluate(out, now)

    # ------------------------------------------------------------------ evaluation
    async def evaluate(self, out: Output, now: datetime) -> None:
        """Evaluate the output; one evaluation at a time, and a request made meanwhile runs
        once more after it rather than waiting (Behavior 3)."""
        if out.lock.locked():
            out.again = now
            return
        async with out.lock:
            while True:
                out.again = None
                await self._evaluate(out, now)
                if out.again is None:
                    return
                now = out.again

    async def _evaluate(self, out: Output, now: datetime) -> None:
        if out.deleted:
            return
        if out.paused_until is not None and out.paused_until <= now:
            async with out.writes:
                until = out.paused_until
                if until is not None and until <= now:
                    if not out.unwritten:
                        await self.storage.set_automation_pause(
                            out.device, out.property, None, None
                        )
                    if out.paused_until == until:
                        out.paused_until, out.unwritten = None, False
        status = self._status(out, now)
        if status != out.status:
            out.status, out.since = status, now
        if out.published != (out.status, out.paused_until):
            if out.published is not None:
                self.bus.publish("automation", {"device": out.device})
            out.published = (out.status, out.paused_until)
        if status.value is None:
            return
        dev = self.registry.get(out.device)
        if dev is None or self._quiet(dev, now) or self.settings.hidden(dev):
            return
        spec = dev.properties.get(out.property)
        setting = spec is not None and setting_type(spec) is not None
        if not can_be_output(dev, out.property, setting):
            return  # an override made it something else; it acts once it qualifies again
        wanted = raw_value(dev, out.property, status.value)
        if dev.state.get(out.property) == wanted:
            return
        conn = self.transports.owner(dev)
        if conn is None or conn.client is None:
            return  # not connected: the first tick after connecting acts
        if self.commands.pending(dev.id, out.property) is not None or out.tried == wanted:
            return
        out.tried = wanted
        reason = status.rule if status.reason == "rule" else status.reason
        detail = {"property": out.property, "value": wanted, "reason": reason}
        await self.storage.audit("sensable", "automation.set", dev.id, detail)
        if out.paused_until is not None or out.deleted:
            return
        try:
            await conn.running.write(dev, out.property, wanted)
        except RuntimeError as exc:
            log.warning("automation send to %s failed: %s", dev.id, exc)
            return
        self.commands.record(dev.id, out.property, wanted)
        if out.paused_until is not None:
            self.commands.replace(dev.id, out.property)

    def _status(self, out: Output, now: datetime) -> Status:
        if not self.features.control:
            return Status("control_off")
        if out.paused_until is not None:
            return Status("paused")
        for rule in out.rules:
            sensor = self.registry.get(rule.sensor)
            if sensor is None or self._quiet(sensor, now):
                return Status("fallback", out.fallback, sensor=rule.sensor)
        holding = [r for r in out.rules if self._holds(r, now)]
        values = {r.set for r in holding}
        if not values:
            return Status("idle")
        if len(values) == 1:
            first = holding[0]
            return Status("rule", first.set, rule=first.id)
        return Status("winner", out.winner)

    def _holds(self, rule: Rule, now: datetime) -> bool:
        sensor = self.registry.get(rule.sensor)
        v = sensor.state.get(rule.property) if sensor is not None else None
        if not isinstance(v, int | float) or isinstance(v, bool) or not rule.past(float(v)):
            return False
        if rule.hold == 0:
            return True  # on the latest reading alone, the stored one at startup included
        return rule.since is not None and now - rule.since >= timedelta(seconds=rule.hold)

    def _quiet(self, dev: Device, now: datetime) -> bool:
        """Removed, offline, stale, or not reported since one of those (Terms). Finding it so
        sets its awaiting flag."""
        stale_after = self.alerts.stale_after(dev)
        if (
            dev.removed
            or dev.availability == "offline"
            or (
                stale_after is not None
                and dev.last_seen is not None
                and now - dev.last_seen > stale_after
            )
        ):
            self._went_quiet(dev.id)
        return dev.id in self._awaiting

    def _went_quiet(self, device: str) -> None:
        if device in self._awaiting:
            return
        self._awaiting.add(device)
        for out in self.outputs.values():
            for rule in out.rules:
                if rule.sensor == device:
                    rule.since = None

    def _touching(self, device: str) -> list[Output]:
        return [
            o
            for o in self.outputs.values()
            if o.device == device or any(r.sensor == device for r in o.rules)
        ]

    async def _write_pause(self, out: Output) -> None:
        async with out.writes:
            until = out.paused_until
            if not out.unwritten or out.deleted:
                return
            detail = {
                "property": out.property,
                "value": self._reported(out),
                "until": until.isoformat() if until else None,
            }
            await self.storage.set_automation_pause(
                out.device,
                out.property,
                until,
                ("sensable", "automation.pause", out.device, detail),
            )
            if out.paused_until == until:  # a newer hand switch is written next time
                out.unwritten = False

    def _reported(self, out: Output) -> Any:
        dev = self.registry.get(out.device)
        return dev.state.get(out.property) if dev is not None else None
