# SPDX-License-Identifier: Apache-2.0
"""Rules and scheduled events that set a device's on/off property.

Specs: docs/specs/automations.md and docs/specs/scheduled-events.md. Rules act while their
condition holds; each output names the value that wins when its rules disagree and a fallback
for when a sensor goes quiet; an event sets the output once, at its time, and its value is
wanted while no rule asks for anything. A hand switch pauses an output for a while, and a
command from the app ends the pause. A value the device does not follow is tried again on a
back-off.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from .remote import setting_type
from .schedule import DAYS, Basis, Event, Occurrence, due, next_occurrence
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
Reason = Literal["rule", "fallback", "winner", "event", "idle", "paused", "control_off"]
TICK = 30.0
# The wait after each try of the same value before the next (docs/specs/scheduled-events.md,
# Behavior 9); the last repeats.
BACKOFF = tuple(timedelta(minutes=m) for m in (1, 2, 4, 8, 16, 30))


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
    events: list[Event] = field(default_factory=list)
    events_through: datetime | None = None  # occurrences up to here have been taken
    scheduled: OnOff | None = None  # the last occurrence's value, while it is wanted
    scheduled_at: datetime | None = None
    next: Occurrence | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    # Evaluate once more, at this time, when the evaluation holding the lock ends.
    again: datetime | None = None
    take: bool = False  # take due occurrences in the next evaluation
    # Serializes the pause's writes, so they commit in the order memory changed.
    writes: asyncio.Lock = field(default_factory=asyncio.Lock)
    deleted: bool = False
    unwritten: bool = False  # a pause set in memory and not yet stored
    dropped: bool = False  # a scheduled value dropped in memory and not yet stored
    # The last try: its raw value, its start and its back-off step (Behavior 9).
    try_value: Any = None
    try_at: datetime | None = None
    step: int = 0
    # Tries for the current wanted value the device has not followed (Behavior 10).
    trying_value: OnOff | None = None
    trying_since: datetime | None = None
    tries: int = 0
    status: Status | None = None
    since: datetime | None = None  # when the status last changed
    published: tuple[Any, ...] | None = None

    def snapshot(self) -> tuple[Any, ...]:
        """What a page shows: a change publishes `automation` (Behavior 11)."""
        return (
            self.status,
            self.paused_until,
            self.scheduled,
            self.scheduled_at,
            self.next,
            self.trying_since,
            self.tries,
        )

    def clear_tries(self) -> None:
        self.trying_value, self.trying_since, self.tries = None, None, 0

    def out(self) -> dict[str, Any]:
        status = self.status or Status("idle")
        return {
            "property": self.property,
            "winner": self.winner,
            "fallback": self.fallback,
            "pause_for": self.pause_for,
            "paused_until": self.paused_until.isoformat() if self.paused_until else None,
            "rules": [r.out() for r in self.rules],
            "events": [e.out() for e in self.events],
            "scheduled": (
                {"value": self.scheduled, "at": self.scheduled_at}
                if self.scheduled is not None
                else None
            ),
            "next": {"value": self.next.value, "at": self.next.at} if self.next else None,
            "status": {
                "reason": status.reason,
                "value": status.value,
                "rule": status.rule,
                "sensor": status.sensor,
                "since": self.since.isoformat() if self.since else None,
                "trying_since": self.trying_since,
                "tries": self.tries,
            },
        }


def event_of(row: dict[str, Any]) -> Event:
    days = row["days"].split(",") if isinstance(row["days"], str) else row["days"]
    return Event(
        row["set"], row["at"], row["time"], row["offset"], frozenset(days), row.get("id", 0)
    )


def event_row(e: dict[str, Any]) -> dict[str, Any]:
    days = ",".join(d for d in DAYS if d in e["days"])
    return {"set": e["set"], "at": e["at"], "time": e["time"], "offset": e["offset"], "days": days}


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
        basis: Callable[[], Basis],
    ) -> None:
        self.registry = registry
        self.settings = settings
        self.storage = storage
        self.bus = bus
        self.alerts = alerts
        self.features = features
        self.transports = transports
        self.commands = commands
        self.basis = basis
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
        events: dict[tuple[str, str], list[Event]] = {}
        for e in await self.storage.load_automation_events():
            events.setdefault((e["device_id"], e["property"]), []).append(event_of(e))
        self.outputs = {
            (o["device_id"], o["property"]): Output(
                o["device_id"],
                o["property"],
                o["winner"],
                o["fallback"],
                o["pause_for"],
                o["paused_until"],
                by_key.get((o["device_id"], o["property"]), []),
                events.get((o["device_id"], o["property"]), []),
                o["events_through"],
                o["scheduled"],
                o["scheduled_at"],
            )
            for o in outs
        }
        now = utcnow()
        await self._check_basis(now)
        if any(o.events_through is None for o in self.outputs.values()):
            await self.storage.fill_events_through(now)
            for o in self.outputs.values():
                o.events_through = o.events_through or now

    async def _check_basis(self, now: datetime) -> bool:
        """Store the schedule basis in force; when it differs from the stored one, every
        output's events are taken from ``now`` on (Behavior 3). Whether it differed."""
        current = self.basis().out()
        stored = await self.storage.schedule_basis()
        if stored == current:
            return False
        if stored is None:
            await self.storage.set_schedule_basis(current, None)
            return False
        await self.storage.set_schedule_basis(current, now)
        for out in self.outputs.values():
            out.events_through = now
        return True

    async def basis_changed(self) -> None:
        """After a change to the site's time zone or location (Behavior 3)."""
        now = utcnow()
        if not await self._check_basis(now):
            return
        basis = self.basis()
        for out in list(self.outputs.values()):
            out.next = next_occurrence(out.events, basis, now) if out.events else None
            await self.evaluate(out, now)

    async def run(self, interval: float = TICK) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.tick()
            except Exception:
                log.exception("automation tick failed")

    async def tick(self, now: datetime | None = None) -> None:
        """Take due occurrences and evaluate each output; a failure stays with its output
        (Behavior 18)."""
        now = now or utcnow()
        for out in list(self.outputs.values()):
            try:
                await self._write_pause(out)
                await self._write_drop(out)
                await self.evaluate(out, now, take=True)
                await self._write_drop(out)
            except Exception:
                log.exception("automation for %s %s failed", out.device, out.property)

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
        events: list[dict[str, Any]],
        actor: str,
        detail: dict[str, Any],
    ) -> Output:
        """Store the output's settings, rules and events. What its old events made due is
        taken first; the new ones are taken from now on (Behavior 6)."""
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
        event_rows = [event_row(e) for e in events]
        out = self.outputs.get((device, prop))
        now = utcnow()
        if out is None:
            out = Output(device, prop, winner, fallback, pause_for, None, [])
        async with out.lock:
            if out.events:
                await self._take(out, now)
            rule_ids, event_ids = await self.storage.save_automation(
                {
                    "device_id": device,
                    "property": prop,
                    "winner": winner,
                    "fallback": fallback,
                    "pause_for": pause_for,
                    "events_through": now,
                },
                rows,
                event_rows,
                (actor, "automation.update", device, detail),
            )
            out.winner, out.fallback, out.pause_for = winner, fallback, pause_for
            out.rules = [
                Rule(i, r["sensor"], r["property"], r["op"], r["value"], r["hold"], r["set"])
                for i, r in zip(rule_ids, rules, strict=True)
            ]
            out.events = [
                event_of({**r, "id": i}) for i, r in zip(event_ids, event_rows, strict=True)
            ]
            out.events_through = now
            out.next = next_occurrence(out.events, self.basis(), now) if out.events else None
            out.try_value = None
            out.clear_tries()
            if not out.events and out.scheduled is not None:
                self._drop(out)
            self.outputs[(device, prop)] = out
        await self._write_drop(out)
        out.published = None  # one event for the save, below, not a second for its status
        await self.evaluate(out, now)
        self.bus.publish("automation", {"device": device})
        return out

    async def delete(self, out: Output, actor: str) -> None:
        await self.storage.delete_automation(
            out.device, out.property, (actor, "automation.delete", out.device, None)
        )
        out.deleted = True  # an evaluation already under way sends nothing more
        del self.outputs[(out.device, out.property)]
        self.bus.publish("automation", {"device": out.device})
        dev = self.registry.get(out.device)
        if dev is not None:
            await self._settled(dev, utcnow())

    async def commanded(self, out: Output, actor: str) -> None:
        """A command from the app for the output's property: it drops the scheduled value and
        ends the pause (Behavior 7)."""
        if out.scheduled is not None:
            self._drop(out)
            await self._write_drop(out)
        await self.resume(out, actor)
        await self.evaluate(out, utcnow())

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
            if was_quiet:
                out.try_value = None  # back from quiet: the next try starts at once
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
                if out.scheduled is not None:
                    self._drop(out)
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
        for out in self._touching(dev.id):
            await self._write_drop(out)

    async def on_availability(self, dev: Device, state: str, now: datetime) -> None:
        if state == "offline":
            self._went_quiet(dev.id)
        for out in self._touching(dev.id):
            await self.evaluate(out, now)

    # ------------------------------------------------------------------ evaluation
    async def evaluate(self, out: Output, now: datetime, take: bool = False) -> None:
        """Evaluate the output, first taking its due occurrences when ``take``; one evaluation
        at a time, and a request made meanwhile runs once more after it rather than waiting
        (docs/specs/automations.md, Behavior 3)."""
        if take:
            out.take = True
        if out.lock.locked():
            out.again = now
            return
        async with out.lock:
            while True:
                out.again = None
                if out.take:
                    out.take = False
                    await self._take(out, now)
                await self._evaluate(out, now)
                self._publish(out)
                if out.again is None:
                    return
                now = out.again

    def _publish(self, out: Output) -> None:
        snap = out.snapshot()
        if out.deleted or out.published == snap:
            return
        if out.published is not None:
            self.bus.publish("automation", {"device": out.device})
        out.published = snap

    async def _take(self, out: Output, now: datetime) -> None:
        """Make the latest due occurrence the scheduled value, ending any pause, and work out
        the next one (docs/specs/scheduled-events.md, Behavior 6). Called under the output's
        lock."""
        if not out.events:
            out.next = None
            return
        basis = self.basis()
        out.next = next_occurrence(out.events, basis, now)
        after = out.events_through or now
        occ = due(out.events, basis, after, now)
        if occ is None:
            out.events_through = max(after, now)
            return
        async with out.writes:
            if not self.features.control:
                values: dict[str, Any] = {"events_through": now}
                await self.storage.take_automation_event(out.device, out.property, values, None)
                out.events_through = now
                return
            had_pause = out.paused_until is not None
            ended = out.paused_until is not None and out.paused_until > now
            values = {"events_through": now, "scheduled": occ.value, "scheduled_at": occ.at}
            if had_pause:
                values["paused_until"] = None
            detail = {
                "property": out.property,
                "value": occ.value,
                "at": occ.at.isoformat(),
                "ended_pause": ended,
            }
            audit = ("sensable", "automation.event", out.device, detail)
            await self.storage.take_automation_event(out.device, out.property, values, audit)
            out.events_through = now
            out.scheduled, out.scheduled_at, out.dropped = occ.value, occ.at, False
            if had_pause:
                out.paused_until, out.unwritten = None, False

    def _drop(self, out: Output) -> None:
        """Drop the scheduled value in memory; `_write_drop` stores it (Behavior 7)."""
        out.scheduled, out.scheduled_at, out.dropped = None, None, True

    async def _write_drop(self, out: Output) -> None:
        async with out.writes:
            if not out.dropped or out.deleted:
                return
            if out.scheduled is None:
                await self.storage.set_automation_scheduled(out.device, out.property, None, None)
            out.dropped = False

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
        dev = self.registry.get(out.device)
        if out.scheduled is not None and (not self.features.control or self._has(out, dev, now)):
            self._drop(out)
        status = self._status(out, now)
        if status != out.status:
            out.status, out.since = status, now
        if out.trying_value != status.value:
            out.clear_tries()
            out.trying_value = status.value
        if status.value is None:
            if dev is not None and not self._pending(out):
                await self._settled(dev, now)
            return
        if dev is None or self._quiet(dev, now) or self.settings.hidden(dev):
            if dev is not None and dev.removed:
                await self.alerts.on_settled(dev, now)  # nothing waits on a removed device
            return
        spec = dev.properties.get(out.property)
        setting = spec is not None and setting_type(spec) is not None
        if not can_be_output(dev, out.property, setting):
            return  # an override made it something else; it acts once it qualifies again
        wanted = raw_value(dev, out.property, status.value)
        if dev.state.get(out.property) == wanted:
            out.clear_tries()
            out.trying_value = status.value
            out.try_value = None  # followed: a later try starts at once
            await self._settled(dev, now)
            return
        conn = self.transports.owner(dev)
        if conn is None or conn.client is None:
            return  # not connected: the first tick after connecting acts
        if self.commands.pending(dev.id, out.property) is not None:
            return
        if out.try_value == wanted:
            assert out.try_at is not None
            if now - out.try_at < BACKOFF[out.step]:
                return
            if out.trying_since is not None:
                await self.alerts.on_try_ended(dev, out.property, out.trying_since, now)
            out.step = min(out.step + 1, len(BACKOFF) - 1)
        else:
            out.step = 0
        out.try_value, out.try_at = wanted, now
        out.trying_since = out.trying_since or now
        out.tries += 1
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

    def _pending(self, out: Output) -> bool:
        """Whether a rule of the output, idle, has its condition met on its sensor's latest
        reading while its hold has not run: the output is still asking
        (docs/specs/automation-not-followed.md, Terms)."""
        if out.status is None or out.status.reason != "idle":
            return False
        for rule in out.rules:
            sensor = self.registry.get(rule.sensor)
            v = sensor.state.get(rule.property) if sensor is not None else None
            if isinstance(v, int | float) and not isinstance(v, bool) and rule.past(float(v)):
                return True
        return False

    async def _settled(self, dev: Device, now: datetime) -> None:
        """One output of the device follows or asks nothing: tell the alert engine, unless
        another of its outputs is still not following (docs/specs/automation-not-followed.md,
        Behavior 7)."""
        if any(o.trying_since is not None for o in self._outputs_of(dev.id)):
            return
        await self.alerts.on_settled(dev, now)

    def is_output(self, dev: Device) -> bool:
        """Whether the device is an automation's output."""
        return bool(self._outputs_of(dev.id))

    def _outputs_of(self, device: str) -> list[Output]:
        return [o for o in self.outputs.values() if o.device == device]

    def _has(self, out: Output, dev: Device | None, now: datetime) -> bool:
        """Whether the device, not quiet, already has the scheduled value (Behavior 7)."""
        if dev is None or out.scheduled is None or out.property not in dev.properties:
            return False
        if self._quiet(dev, now):
            return False
        return dev.state.get(out.property) == raw_value(dev, out.property, out.scheduled)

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
            if out.scheduled is not None:
                return Status("event", out.scheduled)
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
