# SPDX-License-Identifier: Apache-2.0
"""Ingest: a transport's events applied to the registry, storage, alerts, rules and live bus.

Each connection hands over the events of one message at a time (docs/specs/transports.md). An
event naming an ID outside the transport's own, replacing another transport's device, or making a
device past the transport's cap, is refused: dropped, counted and logged.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .commands import CommandTracker
from .connections import MQTT_MESSAGES, drop
from .derived import derive
from .registry import Device
from .transports import (
    Availability,
    Capability,
    DeviceList,
    DeviceSeen,
    Event,
    Health,
    PairingOpened,
    Report,
    WriteFailed,
)

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .automations import Automations
    from .bus import Bus
    from .config import Settings
    from .connections import Connection, Transports
    from .firmware import Firmware
    from .registry import Registry
    from .remote import RemoteSettings
    from .storage.repo import Storage

log = logging.getLogger(__name__)


class Ingest:
    def __init__(
        self,
        settings: Settings,
        registry: Registry,
        storage: Storage,
        alerts: AlertEngine,
        bus: Bus,
        transports: Transports,
    ) -> None:
        self.registry = registry
        self.storage = storage
        self.alerts = alerts
        self.bus = bus
        self.transports = transports
        self.commands = CommandTracker(
            registry,
            bus,
            transports.write,
            settings.command_resend_after,
            settings.command_max_sends,
        )
        # Set once services are built: remote settings see every report (ADR-0026).
        self.remote: RemoteSettings | None = None
        # Set once services are built: rules see every report (docs/specs/automations.md).
        self.automations: Automations | None = None
        # Set once services are built: the firmware status follows every report
        # (docs/specs/firmware-updates.md, Behavior 13).
        self.firmware: Firmware | None = None
        # Set once services are built: the push to admins when a join window opens
        # (docs/specs/pairing-push.md).
        self.pairing: Callable[[str, PairingOpened], Awaitable[None]] | None = None

    # ------------------------------------------------------------------ refusals
    def _refusal(self, conn: Connection, ev: Event, pending: set[str]) -> tuple[str, str] | None:
        """(device ID, reason) when the event is refused, else None. ``pending`` holds the new IDs
        that this message's earlier ``DeviceSeen`` events will create; they count toward the cap."""
        if isinstance(ev, DeviceList | Health | PairingOpened):
            return None
        device_id = ev.info.id if isinstance(ev, DeviceSeen) else ev.id
        reason = conn.plugin.refusal(device_id)
        if reason is not None:
            return device_id, reason
        replaced = None
        if isinstance(ev, DeviceSeen) and ev.replaces is not None:
            reason = conn.plugin.refusal(ev.replaces)
            if reason is not None:
                return ev.replaces, reason
            replaced = self.registry.by_id.get(ev.replaces)
            if replaced is not None and replaced.transport != conn.kind:
                return ev.replaces, "foreign"
        if (
            device_id not in self.registry.by_id
            and device_id not in pending
            and replaced is None
            and not isinstance(ev, WriteFailed)
        ):
            own = sum(1 for d in self.registry.by_id.values() if d.transport == conn.kind)
            if own + len(pending) >= conn.settings.max_devices:
                return device_id, "cap"
            if isinstance(ev, DeviceSeen):
                pending.add(device_id)
        return None

    # ------------------------------------------------------------------ dispatch
    async def apply(self, conn: Connection, events: Sequence[Event], now: datetime) -> None:
        seen: list[DeviceSeen] = []
        pending: set[str] = set()
        described = 0
        listed = False
        for ev in events:
            refused = self._refusal(conn, ev, pending)
            if refused is not None:
                device_id, reason = refused
                drop(conn.kind, reason)
                log.warning(
                    "%s: event for %s refused (%s)",
                    conn.kind,
                    device_id,
                    reason,
                    extra={"transport": conn.kind, "device": device_id, "reason": reason},
                )
                continue
            if isinstance(ev, DeviceSeen):
                seen.append(ev)
                continue
            if seen:
                await self._seen(conn, seen)
                described += len(seen)
                listed, seen = True, []
                pending.clear()
            if isinstance(ev, DeviceList):
                async with self.registry.lock:
                    self.registry.apply_list(conn.kind, ev.ids)
                    await self.storage.apply_list(conn.kind, ev.ids)
                listed = True
            elif isinstance(ev, Report):
                await self._report(conn, ev, now)
            elif isinstance(ev, Availability):
                await self._availability(conn, ev, now)
            elif isinstance(ev, Health):
                self.bus.publish("transport", self.transports.entry(conn.kind))
            elif isinstance(ev, WriteFailed) and self.remote is not None:
                await self.remote.fail(ev.request)
            elif isinstance(ev, PairingOpened) and self.pairing is not None:
                await self.pairing(conn.plugin.title, ev)
        if seen:
            await self._seen(conn, seen)
            described += len(seen)
            listed = True
        if listed:
            self.bus.publish("catalog", {"count": described})

    def _ensure(self, conn: Connection, device_id: str, name: str | None) -> Device:
        """The device, made first when the core does not know it, now owned by ``conn``'s
        transport and, for a transport without a complete list, listed."""
        dev = self.registry.by_id.get(device_id)
        if dev is None:
            dev = Device(
                device_id,
                name or device_id.split(":", 1)[1],
                conn.kind,
                conn.plugin.provisional(device_id),
            )
            self.registry.add(dev)
        dev.transport = conn.kind
        if Capability.complete_list not in conn.plugin.capabilities and not dev.provisional:
            dev.in_catalog = True
        return dev

    def _lists(self, conn: Connection, dev: Device) -> bool:
        return Capability.complete_list not in conn.plugin.capabilities and not dev.provisional

    async def _seen(self, conn: Connection, seen: list[DeviceSeen]) -> None:
        MQTT_MESSAGES.labels(conn.kind, "catalog").inc()
        async with self.registry.lock:
            rows = [
                (
                    self.registry.apply_seen(
                        conn.kind, ev.info, ev.replaces, not conn.plugin.provisional(ev.info.id)
                    ),
                    ev.replaces,
                )
                for ev in seen
            ]
            await self.storage.apply_seen(rows)
        log.info("device list updated", extra={"transport": conn.kind, "devices": len(rows)})

    async def _availability(self, conn: Connection, ev: Availability, now: datetime) -> None:
        MQTT_MESSAGES.labels(conn.kind, "availability").inc()
        if ev.state not in ("online", "offline"):
            return
        async with self.registry.lock:
            dev = self._ensure(conn, ev.id, ev.name)
            was = dev.availability
            dev.availability, dev.availability_at = ev.state, now
        await self.storage.set_availability(
            dev.id,
            dev.friendly_name,
            ev.state,
            now,
            transport=conn.kind,
            listed=self._lists(conn, dev),
        )
        self.bus.publish(
            "availability", {"device": dev.id, "state": ev.state, "ts": now.isoformat()}
        )
        await self.alerts.on_availability(dev, ev.state, now)
        if self.automations is not None:
            await self.automations.on_availability(dev, ev.state, now)
        if self.remote is not None and ev.state == "online" and was != "online":
            await self.remote.on_online(dev)

    async def _report(self, conn: Connection, ev: Report, now: datetime) -> None:
        payload, republish = ev.payload, ev.republish
        async with self.registry.lock:
            dev = self._ensure(conn, ev.id, ev.name)
            if self.automations is not None:
                # Before the tracker and the merge: a hand switch is judged against both.
                self.automations.before_report(dev, payload, republish, now)
            # Before the republish return: the answer to a command for the value the device
            # already has is a republish (docs/specs/command-tracking.md).
            self.commands.observe(dev, payload)
            if not republish:
                MQTT_MESSAGES.labels(conn.kind, "state").inc()
                derived = derive(dev.properties, payload)
                # A payload key naming a derived property is not the device's to set.
                reported = {k: v for k, v in payload.items() if k not in derived}
                values: list[tuple[str, float]] = []
                for key, val in reported.items():
                    spec = dev.spec(key, val)
                    if spec is None:
                        continue
                    v = spec.to_value(val)
                    if v is not None:
                        values.append((key, v))
                values += [(k, v) for k, v in derived.items() if v is not None]
                state: dict[str, Any] = {**reported, **derived}
                dev.state = {**dev.state, **state}
                dev.last_seen = now
        if self.remote is not None:
            # A republish too, for the same reason as commands.observe; it only confirms.
            await self.remote.on_state(dev, payload, republish)
        if republish:
            MQTT_MESSAGES.labels(conn.kind, "republished").inc()
            return
        await self.storage.record_state(
            dev.id,
            dev.friendly_name,
            now,
            payload,
            values,
            dev.state,
            transport=conn.kind,
            listed=self._lists(conn, dev),
        )
        self.bus.publish("state", {"device": dev.id, "ts": now.isoformat(), "state": state})
        await self.alerts.on_values(dev, dict(values), now)
        if self.firmware is not None:
            await self.firmware.on_report(dev, now)
        if self.automations is not None:
            await self.automations.after_report(dev, dict(values), now)
