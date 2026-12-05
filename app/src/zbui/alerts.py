# SPDX-License-Identifier: Apache-2.0
r"""Alert rule engine (docs/specs/alerts-switch.md).

One state machine per (rule, device), at one of the rule's levels::

    ok --breach--> pending --held for `hold`--> firing --back past every level--> ok
         (hold=0 goes straight to firing)          | \--every `repeat`--> reminder
                                                   |--higher level breached--> escalated
                                                   \--back past its level--> eased

A level is breached by a value past it, and left once the value is ``hysteresis`` back past
it. State is persisted so a restart neither forgets nor re-fires active alerts.
"""

from __future__ import annotations

import asyncio
import builtins
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from prometheus_client import Gauge

from .alert_config import RANK, AlertConfig
from .alert_config import Rule as RuleDef
from .config import SiteConfig
from .storage.repo import utcnow

if TYPE_CHECKING:
    from .bus import Bus
    from .device_settings import DeviceSettings
    from .layout import Layout
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

ALERTS_FIRING = Gauge("zbui_alerts_firing", "Alerts currently firing")

Kind = Literal["threshold", "offline", "stale", "battery"]
State = Literal["ok", "pending", "firing"]
EventKind = Literal["fired", "escalated", "eased", "resolved", "reminder"]


def title(kind: EventKind, name: str, severity: str) -> str:
    """One title for the stored event and the push."""
    if kind == "reminder":
        return f"Still active: {name}"
    if kind in ("escalated", "eased"):
        return f"{name}: now {severity}"
    if kind == "resolved":
        return f"Resolved: {name}"
    return name


@dataclass(slots=True)
class Rule:
    id: str
    kind: Kind
    name: str
    levels: tuple[tuple[str, float | None], ...]
    """The levels that are on, from info to critical, with their values (None: no value)."""
    property: str | None = None
    direction: Literal["above", "below"] | None = None
    hysteresis: float = 0.0
    hold: timedelta = timedelta(0)
    repeat: timedelta | None = None
    device: str | None = None
    location: str | None = None

    @builtins.property  # the field `property` shadows the builtin in this class body
    def severity(self) -> str:
        """The highest level that is on."""
        return self.levels[-1][0] if self.levels else "info"

    def value_of(self, severity: str) -> float | None:
        return next((v for s, v in self.levels if s == severity), None)

    def _past(self, v: float, bound: float) -> bool:
        return v > bound if self.direction == "above" else v < bound

    def breached(self, v: float) -> str | None:
        """The highest level ``v`` breaches."""
        hit = [s for s, bound in self.levels if bound is not None and self._past(v, bound)]
        return hit[-1] if hit else None

    def back_past(self, severity: str, v: float) -> bool:
        bound = self.value_of(severity)
        if bound is None:
            return True
        if self.direction == "above":
            return v <= bound - self.hysteresis
        return v >= bound + self.hysteresis

    def held(self, current: str, v: float) -> str | None:
        """The highest level, no higher than ``current``, that ``v`` is not back past."""
        for s, _ in reversed(self.levels):
            if RANK[s] <= RANK[current] and not self.back_past(s, v):
                return s
        return None


def _rule(r: RuleDef, default_repeat: timedelta | None) -> Rule:
    return Rule(
        id=r.id,
        kind="threshold",
        name=r.name,
        levels=tuple(r.levels.on()),
        property=r.property,
        direction=r.direction,
        hysteresis=r.hysteresis,
        hold=r.hold,
        repeat=r.repeat or default_repeat,
        device=r.device,
        location=r.location,
    )


@dataclass(slots=True)
class AlertState:
    rule_id: str
    device_id: str
    state: State = "ok"
    since: datetime = field(default_factory=utcnow)
    value: float | None = None
    last_notified_at: datetime | None = None
    level: str | None = None
    peak: str | None = None

    @property
    def key(self) -> str:
        return f"{self.rule_id}|{self.device_id}"

    def row(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "rule_id": self.rule_id,
            "device_id": self.device_id,
            "state": self.state,
            "since": self.since,
            "value": self.value,
            "last_notified_at": self.last_notified_at,
            "severity": self.level,
            "peak": self.peak,
        }


@dataclass(slots=True)
class AlertEvent:
    kind: EventKind
    rule: Rule
    device: Device
    ts: datetime
    value: float | None
    unit: str | None
    label: str
    location: str | None
    location_id: str | None
    location_path: frozenset[str]
    """The device's location and every location containing it."""
    severity: str
    """The alert's level; for ``resolved``, the highest it reached while firing."""

    def as_dict(self) -> dict[str, Any]:
        bound = self.rule.value_of(self.severity)
        return {
            "kind": self.kind,
            "rule_id": self.rule.id,
            "rule_name": self.rule.name,
            "rule_kind": self.rule.kind,
            "severity": self.severity,
            "device_id": self.device.id,
            "device_label": self.label,
            "location": self.location,
            "location_id": self.location_id,
            "property": self.rule.property,
            "value": self.value,
            "unit": self.unit,
            "above": bound if self.rule.direction == "above" else None,
            "below": bound if self.rule.direction == "below" else None,
            "ts": self.ts.isoformat(),
        }


class AlertEngine:
    def __init__(
        self,
        cfg: SiteConfig,
        registry: Registry,
        storage: Storage,
        bus: Bus,
        layout: Layout,
        settings: DeviceSettings,
        conf: AlertConfig,
    ) -> None:
        self.cfg = cfg
        self.conf = conf
        self.settings = settings
        self.layout = layout
        self.registry = registry
        self.storage = storage
        self.bus = bus
        self.rules: dict[str, Rule] = {}
        self.builtin: dict[str, Rule] = {}
        self._prev: dict[str, Rule] = {}
        self._gone: dict[str, Rule] = {}
        self.reload(fresh=True)
        self.states: dict[str, AlertState] = {}
        self.listeners: list[Callable[[AlertEvent], Awaitable[None]]] = []
        self.lock = asyncio.Lock()  # re-evaluation, and the rule swap before it

    def reload(self, *, fresh: bool = False) -> None:
        """Rebuild the rules from ``conf``. Unless ``fresh``, remember the rules as they were,
        so the next ``rescope`` can end what a change took away."""
        s = self.conf.settings
        default = s.repeat
        b = s.battery_low
        builtin = {
            "offline": Rule(
                "offline",
                "offline",
                "Device offline",
                ((s.offline.severity, None),),
                repeat=default,
            ),
            "stale": Rule(
                "stale", "stale", "No recent data", ((s.stale.severity, None),), repeat=default
            ),
            "battery-low": Rule(
                "battery-low",
                "battery",
                "Battery low",
                ((b.severity, b.percent),),
                property="battery",
                direction="below",
                hysteresis=b.hysteresis,
                repeat=b.repeat or default,
            ),
        }
        rules = {r.id: _rule(r, default) for r in self.conf.rules}
        if not fresh:
            self._prev.update({k: v for k, v in self.rules.items() if k not in self._prev})
            self._gone.update({k: v for k, v in self.rules.items() if k not in rules})
            for k in rules:
                self._gone.pop(k, None)
        self.rules, self.builtin = rules, builtin

    async def load(self) -> None:
        for row in await self.storage.load_alert_states():
            st = AlertState(
                row["rule_id"],
                row["device_id"],
                row["state"],
                row["since"],
                row["value"],
                row["last_notified_at"],
                row.get("severity"),
                row.get("peak"),
            )
            self.states[st.key] = st
        self._update_gauge()

    def _rule_of(self, rule_id: str) -> Rule | None:
        return self.rules.get(rule_id) or self.builtin.get(rule_id)

    def _level(self, st: AlertState, rule: Rule) -> str:
        """The alert's level; a row from before levels existed is at the rule's."""
        return st.level or rule.severity

    def listed_rules(self) -> list[Rule]:
        """The rules a user can mute: the built-ins that are on, then the rules with a level
        on, in the order ``AlertConfig.rules`` gives them."""
        on = [r for k, r in self.builtin.items() if self._site_on(k)]
        return on + [r for r in self.rules.values() if r.levels]

    # ------------------------------------------------------------------ matching
    def rules_for(self, dev: Device) -> list[Rule]:
        if self.settings.hidden(dev):
            return []
        locs = self.layout.ancestors(self.layout.location_of(dev))
        out = []
        for r in self.rules.values():
            if not r.levels:
                continue
            if r.device and r.device not in (dev.friendly_name, dev.id):
                continue
            if r.location and r.location not in locs:
                continue
            out.append(r)
        return out

    def _label(self, dev: Device) -> tuple[str, str | None, str | None]:
        """The device's label, and its location's name and id."""
        loc = self.layout.find(self.layout.location_of(dev))
        label = dev.override(self.cfg).label or dev.friendly_name
        return label, loc.name if loc else None, loc.id if loc else None

    def _state(self, rule: Rule, dev: Device) -> AlertState:
        key = f"{rule.id}|{dev.id}"
        st = self.states.get(key)
        if st is None:
            st = self.states[key] = AlertState(rule.id, dev.id)
        return st

    # ------------------------------------------------------------------ transitions
    async def _set(
        self,
        rule: Rule,
        dev: Device,
        st: AlertState,
        new: State,
        level: str | None,
        now: datetime,
        value: float | None,
        kind: EventKind | None = None,
    ) -> None:
        severity = level or "info"
        if kind == "resolved":
            severity = st.peak or st.level or rule.severity
        if new != st.state:
            st.since = now
        st.state, st.value = new, value
        if kind in ("fired", "escalated"):
            st.last_notified_at = now
        if new == "firing":
            assert level is not None
            st.level = level
            st.peak = (
                level
                if kind == "fired" or st.peak is None
                else max(st.peak, level, key=RANK.__getitem__)
            )
        elif new == "pending":
            st.level, st.peak = level, None
        else:
            st.level, st.peak = None, None
        await self.storage.save_alert_state(st.row())
        if kind:
            await self._emit(kind, rule, dev, now, value, severity)
        self._update_gauge()

    async def _end(self, rule: Rule, dev: Device, st: AlertState, now: datetime) -> None:
        """Return the alert to ok: a firing one with ``resolved``, a pending one silently."""
        kind: EventKind | None = "resolved" if st.state == "firing" else None
        await self._set(rule, dev, st, "ok", None, now, st.value, kind)

    async def _emit(
        self,
        kind: EventKind,
        rule: Rule,
        dev: Device,
        now: datetime,
        value: float | None,
        severity: str,
    ) -> None:
        label, loc, loc_id = self._label(dev)
        spec = dev.properties.get(rule.property or "")
        unit = spec.unit if spec else None
        path = frozenset(self.layout.ancestors(loc_id))
        ev = AlertEvent(kind, rule, dev, now, value, unit, label, loc, loc_id, path, severity)
        await self.storage.add_alert_event(
            {
                "ts": now,
                "rule_id": rule.id,
                "device_id": dev.id,
                "kind": kind,
                "severity": severity,
                "title": title(kind, rule.name, severity),
                "body": label,
                "value": value,
            }
        )
        log.info("alert", extra={"alert": ev.as_dict()})
        self.bus.publish("alert", ev.as_dict())
        for fn in self.listeners:
            try:
                await fn(ev)
            except Exception:
                log.exception("alert listener failed")

    def _update_gauge(self) -> None:
        ALERTS_FIRING.set(
            sum(
                1
                for s in self.states.values()
                if s.state == "firing" and self._rule_of(s.rule_id) is not None
            )
        )

    # ------------------------------------------------------------------ inputs
    async def _firing(
        self, rule: Rule, dev: Device, st: AlertState, v: float, now: datetime
    ) -> None:
        current = self._level(st, rule)
        top = rule.breached(v)
        if top is not None and RANK[top] > RANK[current]:
            await self._set(rule, dev, st, "firing", top, now, v, "escalated")
            return
        keep = rule.held(current, v)
        if keep is None:
            await self._set(rule, dev, st, "ok", None, now, v, "resolved")
        elif keep != current:
            await self._set(rule, dev, st, "firing", keep, now, v, "eased")
        else:
            st.value = v

    async def _eval_value(self, rule: Rule, dev: Device, v: float, now: datetime) -> None:
        st = self._state(rule, dev)
        top = rule.breached(v)
        if st.state == "ok":
            if top is not None:
                if rule.hold:
                    await self._set(rule, dev, st, "pending", top, now, v)
                else:
                    await self._set(rule, dev, st, "firing", top, now, v, "fired")
        elif st.state == "pending":
            if top is None:
                await self._set(rule, dev, st, "ok", None, now, v)
            elif now - st.since >= rule.hold:
                await self._set(rule, dev, st, "firing", top, now, v, "fired")
            else:
                st.level, st.value = top, v
                await self.storage.save_alert_state(st.row())
        else:
            await self._firing(rule, dev, st, v, now)

    async def on_values(self, dev: Device, values: dict[str, float], now: datetime) -> None:
        stale = self.builtin["stale"]
        st = self.states.get(f"{stale.id}|{dev.id}")
        if st and st.state != "ok":
            await self._end(stale, dev, st, now)
        if self.settings.hidden(dev):
            return
        rules = self.rules_for(dev)
        if dev.battery_powered and self._builtin_on("battery-low", dev):
            rules = [*rules, self.builtin["battery-low"]]
        for rule in rules:
            if rule.property in values:
                await self._eval_value(rule, dev, values[rule.property], now)

    async def on_availability(self, dev: Device, state: str, now: datetime) -> None:
        if not self._builtin_on("offline", dev) or self.settings.hidden(dev):
            return
        rule = self.builtin["offline"]
        st = self._state(rule, dev)
        if state == "offline" and st.state != "firing":
            await self._set(rule, dev, st, "firing", rule.severity, now, None, "fired")
        elif state == "online" and st.state == "firing":
            await self._set(rule, dev, st, "ok", None, now, None, "resolved")

    async def tick(self, now: datetime | None = None) -> None:
        """Periodic: pending→firing after hold, stale detection, reminders."""
        now = now or utcnow()
        for dev in list(self.registry.by_id.values()):
            if self.settings.hidden(dev) or dev.removed:
                continue
            if not self._builtin_on("stale", dev):
                continue
            stale_after = self._stale_after(dev)
            if stale_after and dev.last_seen and now - dev.last_seen > stale_after:
                rule = self.builtin["stale"]
                st = self._state(rule, dev)
                if st.state != "firing":
                    await self._set(rule, dev, st, "firing", rule.severity, now, None, "fired")
        for st in list(self.states.values()):
            d = self.registry.by_id.get(st.device_id)
            r = self._rule_of(st.rule_id)
            if d is None or r is None:
                continue
            dev, rule = d, r
            if st.state == "pending" and now - st.since >= rule.hold:
                level = self._level(st, rule)
                await self._set(rule, dev, st, "firing", level, now, st.value, "fired")
            elif (
                st.state == "firing"
                and rule.repeat
                and st.last_notified_at
                and now - st.last_notified_at >= rule.repeat
            ):
                st.last_notified_at = now
                await self.storage.save_alert_state(st.row())
                await self._emit("reminder", rule, dev, now, st.value, self._level(st, rule))

    def _stale_after(self, dev: Device) -> timedelta | None:
        return self.settings.of(dev).stale_after or self.conf.stale_after_default

    def _builtin_on(self, rule_id: str, dev: Device) -> bool:
        """Whether the built-in rule `offline`, `battery-low` or `stale` is on for the device.
        Not whether the device has a battery: a device Zigbee2MQTT does not list learns that
        only from its own messages, which a restart forgets."""
        if rule_id == "stale":
            return self._site_on("stale") and bool(self._stale_after(dev))
        return self._site_on(rule_id)

    def _site_on(self, rule_id: str) -> bool:
        s = self.conf.settings
        if rule_id == "offline":
            return s.offline.on
        if rule_id == "stale":
            return s.stale.on
        return s.battery_low.on

    async def rescope(self, now: datetime | None = None, *, reload: bool = False) -> None:
        """Re-evaluate every active alert against the rules in force (docs/specs/
        alerts-switch.md, Behavior 7): end those of a hidden device, of a rule taken away, no
        longer matching, with no level on or with its property or direction changed, and of a
        built-in turned off; move the rest to the level their last value now gives. With
        ``reload``, first rebuild the rules from ``conf``, under the same lock, so no
        re-evaluation already running sees the new rules with the old ones' record."""
        now = now or utcnow()
        async with self.lock:
            if reload:
                self.reload()
            gone, self._gone = self._gone, {}
            prev, self._prev = self._prev, {}
            for st in list(self.states.values()):
                dev = self.registry.by_id.get(st.device_id)
                if st.rule_id in gone:
                    if st.state != "ok" and dev is not None:
                        await self._end(gone[st.rule_id], dev, st, now)
                    del self.states[st.key]
                    continue
                rule = self._rule_of(st.rule_id)
                if st.state == "ok" or rule is None or dev is None:
                    continue
                old = prev.get(st.rule_id)
                if (
                    self.settings.hidden(dev)
                    or (rule.kind == "threshold" and rule not in self.rules_for(dev))
                    or (st.rule_id in self.builtin and not self._builtin_on(st.rule_id, dev))
                    or (
                        old is not None
                        and (old.property, old.direction) != (rule.property, rule.direction)
                    )
                ):
                    await self._end(rule, dev, st, now)
                elif rule.kind in ("offline", "stale", "battery"):
                    await self._builtin_level(rule, dev, st, now)
                elif st.value is not None:
                    await self._reevaluate(rule, dev, st, st.value, now)
            for rule_id in gone:
                await self.storage.delete_alert_states(rule_id)
            self._update_gauge()

    async def _builtin_level(self, rule: Rule, dev: Device, st: AlertState, now: datetime) -> None:
        if st.level not in (None, rule.severity):
            st.level = rule.severity
            st.peak = rule.severity if st.state == "firing" else None
            await self.storage.save_alert_state(st.row())
        if rule.kind == "battery" and st.value is not None:
            await self._reevaluate(rule, dev, st, st.value, now)

    async def _reevaluate(
        self, rule: Rule, dev: Device, st: AlertState, v: float, now: datetime
    ) -> None:
        if st.state == "pending":
            top = rule.breached(v)
            if top is None:
                await self._set(rule, dev, st, "ok", None, now, v)
            else:
                st.level = top
        else:
            await self._firing(rule, dev, st, v, now)

    async def store_levels(self) -> None:
        """Write each active alert's level, so none reads from before levels existed."""
        for st in self.states.values():
            rule = self._rule_of(st.rule_id)
            if st.state == "ok" or rule is None or st.level is not None:
                continue
            st.level = rule.severity
            if st.state == "firing":
                st.peak = st.peak or rule.severity
            await self.storage.save_alert_state(st.row())

    def active(self) -> list[dict[str, Any]]:
        out = []
        for st in self.states.values():
            if st.state == "ok":
                continue
            rule = self._rule_of(st.rule_id)
            dev = self.registry.by_id.get(st.device_id)
            if rule is None or dev is None:
                continue
            label, loc, _ = self._label(dev)
            out.append(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.name,
                    "rule_kind": rule.kind,
                    "severity": self._level(st, rule),
                    "state": st.state,
                    "since": st.since,
                    "device_id": dev.id,
                    "device_label": label,
                    "location": loc,
                    "property": rule.property,
                    "value": st.value,
                }
            )
        return sorted(out, key=lambda a: a["since"], reverse=True)

    async def run(self, interval: float = 30.0) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("alert tick failed")
            await asyncio.sleep(interval)
