# SPDX-License-Identifier: Apache-2.0
r"""Alert rule engine.

Per (rule, device) state machine::

    ok --breach--> pending --held for `for`--> firing --crossed clear bound--> ok
         (for=0 goes straight to firing)          \--every `repeat`--> reminder

Hysteresis comes from the separate clear bound; debounce from ``for``. State is persisted
so a restart neither forgets nor re-fires active alerts.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from prometheus_client import Gauge

from .config import SiteConfig, ThresholdRule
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


@dataclass(slots=True)
class Rule:
    id: str
    kind: Kind
    name: str
    severity: str = "warning"
    property: str | None = None
    above: float | None = None
    below: float | None = None
    hysteresis: float = 0.0
    hold: timedelta = timedelta(0)
    repeat: timedelta | None = None

    def breach(self, v: float) -> bool:
        if self.below is not None:
            return v < self.below
        return self.above is not None and v > self.above

    def cleared(self, v: float) -> bool:
        if self.below is not None:
            return v >= self.below + self.hysteresis
        return self.above is not None and v <= self.above - self.hysteresis


@dataclass(slots=True)
class AlertState:
    rule_id: str
    device_id: str
    state: State = "ok"
    since: datetime = field(default_factory=utcnow)
    value: float | None = None
    last_notified_at: datetime | None = None

    @property
    def key(self) -> str:
        return f"{self.rule_id}|{self.device_id}"


@dataclass(slots=True)
class AlertEvent:
    kind: Literal["fired", "resolved", "reminder"]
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

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "rule_id": self.rule.id,
            "rule_name": self.rule.name,
            "rule_kind": self.rule.kind,
            "severity": self.rule.severity,
            "device_id": self.device.id,
            "device_label": self.label,
            "location": self.location,
            "location_id": self.location_id,
            "property": self.rule.property,
            "value": self.value,
            "unit": self.unit,
            "above": self.rule.above,
            "below": self.rule.below,
            "ts": self.ts.isoformat(),
        }


def _threshold(r: ThresholdRule, default_repeat: timedelta) -> Rule:
    assert r.id is not None
    return Rule(
        id=r.id,
        kind="threshold",
        name=r.name,
        severity=r.severity,
        property=r.property,
        above=r.above,
        below=r.below,
        hysteresis=r.hysteresis,
        hold=r.for_,
        repeat=r.repeat or default_repeat,
    )


class AlertEngine:
    def __init__(
        self,
        cfg: SiteConfig,
        registry: Registry,
        storage: Storage,
        bus: Bus,
        layout: Layout,
        settings: DeviceSettings,
    ) -> None:
        self.cfg = cfg
        self.settings = settings
        self.layout = layout
        self.registry = registry
        self.storage = storage
        self.bus = bus
        d = cfg.alerts.defaults
        self.rules = {r.id: _threshold(r, d.repeat) for r in cfg.alerts.rules if r.id}
        self.builtin = {
            "offline": Rule("offline", "offline", "Device offline", "warning", repeat=d.repeat),
            "stale": Rule("stale", "stale", "No recent data", "warning", repeat=d.repeat),
            "battery-low": Rule(
                "battery-low",
                "battery",
                "Battery low",
                "info",
                property="battery",
                below=d.battery_low,
                hysteresis=5,
                repeat=timedelta(days=1),
            ),
        }
        self.states: dict[str, AlertState] = {}
        self.listeners: list[Callable[[AlertEvent], Awaitable[None]]] = []

    async def load(self) -> None:
        for row in await self.storage.load_alert_states():
            st = AlertState(
                row["rule_id"],
                row["device_id"],
                row["state"],
                row["since"],
                row["value"],
                row["last_notified_at"],
            )
            self.states[st.key] = st
        self._update_gauge()

    def listed_rules(self) -> list[Rule]:
        """The rules a user can mute: the built-ins the config leaves on, ``stale`` always
        (any device may have its own ``stale_after``), then the config's rules in order."""
        on = [r for k, r in self.builtin.items() if k == "stale" or self._site_on(k)]
        return on + list(self.rules.values())

    # ------------------------------------------------------------------ matching
    def rules_for(self, dev: Device) -> list[Rule]:
        if self.settings.hidden(dev):
            return []
        locs = self.layout.ancestors(self.layout.location_of(dev))
        out = []
        for cr in self.cfg.alerts.rules:
            m = cr.match
            if m.device and m.device not in (dev.friendly_name, dev.id):
                continue
            if m.location and m.location not in locs:
                continue
            if cr.id:
                out.append(self.rules[cr.id])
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
    async def _transition(
        self,
        rule: Rule,
        dev: Device,
        st: AlertState,
        new: State,
        now: datetime,
        value: float | None,
    ) -> None:
        old = st.state
        st.state, st.since, st.value = new, now, value
        kind: Literal["fired", "resolved"] | None = None
        if new == "firing" and old != "firing":
            kind = "fired"
            st.last_notified_at = now
        elif new == "ok" and old == "firing":
            kind = "resolved"
        await self.storage.save_alert_state(
            {
                "key": st.key,
                "rule_id": st.rule_id,
                "device_id": st.device_id,
                "state": st.state,
                "since": st.since,
                "value": st.value,
                "last_notified_at": st.last_notified_at,
            }
        )
        if kind:
            await self._emit(kind, rule, dev, now, value)
        self._update_gauge()

    async def _emit(
        self,
        kind: Literal["fired", "resolved", "reminder"],
        rule: Rule,
        dev: Device,
        now: datetime,
        value: float | None,
    ) -> None:
        label, loc, loc_id = self._label(dev)
        spec = dev.properties.get(rule.property or "")
        unit = spec.unit if spec else None
        path = frozenset(self.layout.ancestors(loc_id))
        ev = AlertEvent(kind, rule, dev, now, value, unit, label, loc, loc_id, path)
        title = f"{rule.name}" if kind != "resolved" else f"Resolved: {rule.name}"
        await self.storage.add_alert_event(
            {
                "ts": now,
                "rule_id": rule.id,
                "device_id": dev.id,
                "kind": kind,
                "severity": rule.severity,
                "title": title,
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
        ALERTS_FIRING.set(sum(1 for s in self.states.values() if s.state == "firing"))

    # ------------------------------------------------------------------ inputs
    async def _eval_value(self, rule: Rule, dev: Device, v: float, now: datetime) -> None:
        st = self._state(rule, dev)
        if st.state == "ok":
            if rule.breach(v):
                await self._transition(
                    rule, dev, st, "firing" if not rule.hold else "pending", now, v
                )
        elif st.state == "pending":
            if not rule.breach(v):
                await self._transition(rule, dev, st, "ok", now, v)
            elif now - st.since >= rule.hold:
                await self._transition(rule, dev, st, "firing", now, v)
            else:
                st.value = v
        elif st.state == "firing":
            if rule.cleared(v):
                await self._transition(rule, dev, st, "ok", now, v)
            else:
                st.value = v

    async def on_values(self, dev: Device, values: dict[str, float], now: datetime) -> None:
        stale = self.builtin["stale"]
        st = self.states.get(f"{stale.id}|{dev.id}")
        if st and st.state != "ok":
            await self._transition(stale, dev, st, "ok", now, None)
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
            await self._transition(rule, dev, st, "firing", now, None)
        elif state == "online" and st.state == "firing":
            await self._transition(rule, dev, st, "ok", now, None)

    async def tick(self, now: datetime | None = None) -> None:
        """Periodic: pending→firing after hold, stale detection, reminders."""
        now = now or utcnow()
        for dev in list(self.registry.by_id.values()):
            if self.settings.hidden(dev) or dev.removed:
                continue
            stale_after = self._stale_after(dev)
            if stale_after and dev.last_seen and now - dev.last_seen > stale_after:
                rule = self.builtin["stale"]
                st = self._state(rule, dev)
                if st.state != "firing":
                    await self._transition(rule, dev, st, "firing", now, None)
        for st in list(self.states.values()):
            d = self.registry.by_id.get(st.device_id)
            r = self.rules.get(st.rule_id) or self.builtin.get(st.rule_id)
            if d is None or r is None:
                continue
            dev, rule = d, r
            if st.state == "pending" and now - st.since >= rule.hold:
                await self._transition(rule, dev, st, "firing", now, st.value)
            elif (
                st.state == "firing"
                and rule.repeat
                and st.last_notified_at
                and now - st.last_notified_at >= rule.repeat
            ):
                st.last_notified_at = now
                await self.storage.save_alert_state(
                    {
                        "key": st.key,
                        "rule_id": st.rule_id,
                        "device_id": st.device_id,
                        "state": st.state,
                        "since": st.since,
                        "value": st.value,
                        "last_notified_at": now,
                    }
                )
                await self._emit("reminder", rule, dev, now, st.value)

    def _stale_after(self, dev: Device) -> timedelta | None:
        return self.settings.of(dev).stale_after or self.cfg.alerts.defaults.stale_after

    def _builtin_on(self, rule_id: str, dev: Device) -> bool:
        """Whether the config turns the built-in rule `offline`, `battery-low` or `stale` on for
        the device. Not whether the device has a battery: a device Zigbee2MQTT does not list
        learns that only from its own messages, which a restart forgets."""
        if rule_id == "stale":
            return bool(self._stale_after(dev))
        return self._site_on(rule_id)

    def _site_on(self, rule_id: str) -> bool:
        """Whether the config turns the built-in rule `offline` or `battery-low` on."""
        d = self.cfg.alerts.defaults
        return d.offline if rule_id == "offline" else d.battery_low is not None

    async def rescope(self, now: datetime | None = None) -> None:
        """Return to ok every pending or firing alert of a hidden device, every config-rule
        alert whose device the rule no longer matches, and every built-in alert whose rule the
        config turns off for its device."""
        now = now or utcnow()
        for st in list(self.states.values()):
            rule = self.rules.get(st.rule_id) or self.builtin.get(st.rule_id)
            dev = self.registry.by_id.get(st.device_id)
            if st.state == "ok" or rule is None or dev is None:
                continue
            if (
                self.settings.hidden(dev)
                or (st.rule_id in self.rules and rule not in self.rules_for(dev))
                or (st.rule_id in self.builtin and not self._builtin_on(st.rule_id, dev))
            ):
                await self._transition(rule, dev, st, "ok", now, st.value)

    def active(self) -> list[dict[str, Any]]:
        out = []
        for st in self.states.values():
            if st.state == "ok":
                continue
            rule = self.rules.get(st.rule_id) or self.builtin.get(st.rule_id)
            dev = self.registry.by_id.get(st.device_id)
            if rule is None or dev is None:
                continue
            label, loc, _ = self._label(dev)
            out.append(
                {
                    "rule_id": rule.id,
                    "rule_name": rule.name,
                    "rule_kind": rule.kind,
                    "severity": rule.severity,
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
