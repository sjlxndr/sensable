# SPDX-License-Identifier: Apache-2.0
"""Per-device settings in effect, from the config or from the database (docs/specs/device-settings.md).

``DeviceSettings`` answers a device's ``hidden``, ``stale_after`` and ``panels``.
``DeviceSettingsAdmin`` is the admin's write path: every change takes one lock, is committed,
and only then replaces what ``DeviceSettings`` answers.
"""

from __future__ import annotations

import asyncio
import logging
import math
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .config import CompareRef, CyclesPanel, DeviceOverride, SiteConfig, parse_duration
from .layout import new_id
from .naming import CONTROL, trim

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MAX_TITLE = 60
MAX_PANELS = 20
MIN_STALE = timedelta(minutes=1)
MAX_STALE = timedelta(days=365)
PANEL_TYPES = ("numeric", "binary")
SWITCH_FIRST = (
    "device settings come from config/zbui.yaml; switch with POST /api/v1/device-settings/import "
    "first"
)


class DeviceSettingsError(Exception):
    def __init__(self, status: int, detail: str, body: dict[str, Any] | None = None) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail
        self.body = body


@dataclass(frozen=True)
class Entry:
    hidden: bool = False
    stale_after: timedelta | None = None
    panels: tuple[CyclesPanel, ...] = ()


EMPTY = Entry()


def holds_setting(ov: DeviceOverride) -> bool:
    return bool(ov.panels) or ov.hidden or ov.stale_after is not None


# ---------------------------------------------------------------- validation
def clean_title(raw: str) -> str:
    title = trim(raw)
    if not title:
        raise ValueError("title must not be empty")
    if len(title) > MAX_TITLE:
        raise ValueError(f"title must be at most {MAX_TITLE} characters")
    if CONTROL.search(title):
        raise ValueError("title must not contain control characters")
    return title


def check_stale_after(td: timedelta) -> timedelta:
    if td.microseconds or not MIN_STALE <= td <= MAX_STALE:
        raise ValueError("stale_after must be a whole number of seconds from 1 minute to 365 days")
    return td


def parse_stale_after(value: str | int | float) -> timedelta:
    try:
        return check_stale_after(parse_duration(value))
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"stale_after: {exc}") from None


def check_property(dev: Device, prop: str, types: tuple[str, ...], field: str) -> None:
    spec = dev.properties.get(prop)
    if spec is None or spec.type not in types:
        kinds = " or ".join(types)
        raise ValueError(f"{field}: {prop!r} is not a {kinds} property of the device")


def check_above(above: float) -> float:
    if not math.isfinite(above):
        raise ValueError("above must be a finite number")
    return above


# ---------------------------------------------------------------- reader
class DeviceSettings:
    def __init__(self, cfg: SiteConfig) -> None:
        self.cfg = cfg
        self.database = False
        self._rows: dict[str, Entry] = {}

    def load(self, rows: dict[str, Entry]) -> None:
        self.database = True
        self._rows = dict(rows)

    @property
    def source(self) -> str:
        return "database" if self.database else "config"

    @property
    def rows(self) -> dict[str, Entry]:
        return dict(self._rows)

    def of(self, dev: Device) -> Entry:
        if self.database:
            return self._rows.get(dev.id, EMPTY)
        ov = dev.override(self.cfg)
        return Entry(ov.hidden, ov.stale_after, tuple(ov.panels))

    def hidden(self, dev: Device) -> bool:
        return self.of(dev).hidden


def _row(device_id: str, e: Entry) -> dict[str, Any]:
    return {
        "device_id": device_id,
        "hidden": e.hidden,
        "stale_after_seconds": int(e.stale_after.total_seconds()) if e.stale_after else None,
        "panels": [p.model_dump(mode="json") for p in e.panels],
    }


def _entry(row: dict[str, Any]) -> Entry:
    secs = row["stale_after_seconds"]
    return Entry(
        hidden=bool(row["hidden"]),
        stale_after=timedelta(seconds=secs) if secs is not None else None,
        panels=tuple(CyclesPanel.model_validate(p) for p in row["panels"]),
    )


# ---------------------------------------------------------------- writer
class DeviceSettingsAdmin:
    """The admin's write path for per-device settings."""

    def __init__(
        self,
        cfg: SiteConfig,
        settings: DeviceSettings,
        storage: Storage,
        registry: Registry,
        alerts: AlertEngine,
        bus: Bus,
    ) -> None:
        self.cfg = cfg
        self.settings = settings
        self.storage = storage
        self.registry = registry
        self.alerts = alerts
        self.bus = bus
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        if not await self.storage.device_settings_in_database():
            return
        self.settings.load(
            {r["device_id"]: _entry(r) for r in await self.storage.load_device_settings()}
        )
        ovs = self.cfg.devices.values()
        panels = sum(1 for o in ovs if o.panels)
        hidden = sum(1 for o in ovs if o.hidden)
        stale = sum(1 for o in ovs if o.stale_after is not None)
        if panels or hidden or stale:
            log.warning(
                "config/zbui.yaml no longer sets per-device settings (docs/specs/device-settings.md):"
                " its %d panels, %d hidden and %d stale_after entries under devices are ignored",
                panels,
                hidden,
                stale,
            )

    # ------------------------------------------------------------ switch
    def plan_import(self) -> tuple[dict[str, Entry], dict[str, Any]]:
        if self.settings.database:
            raise DeviceSettingsError(409, "device settings are already managed in zbui")
        catalog = [d for d in self.registry.by_id.values() if d.in_catalog]
        by_key = {k: d for d in catalog for k in (d.id, d.friendly_name)}
        rows: dict[str, Entry] = {}
        picked: set[str] = set()
        unresolved_compare: list[str] = []
        invalid: list[str] = []
        panel_count = 0
        for dev in catalog:
            key = dev.friendly_name if dev.friendly_name in self.cfg.devices else dev.id
            ov = self.cfg.devices.get(key)
            if ov is None or not holds_setting(ov):
                continue
            picked.add(key)
            where = f"devices.{key}"
            if ov.stale_after is not None:
                try:
                    check_stale_after(ov.stale_after)
                except ValueError as exc:
                    invalid.append(f"{where}.stale_after: {exc}")
            if len(ov.panels) > MAX_PANELS:
                invalid.append(f"{where}.panels: a device holds at most {MAX_PANELS} panels")
            panels = []
            for p in ov.panels:
                at = f"{where}.panels.{p.id}"
                compare = None
                try:
                    clean_title(p.title)
                except ValueError as exc:
                    invalid.append(f"{at}.title: {exc}")
                try:
                    check_property(dev, p.property, PANEL_TYPES, "property")
                except ValueError as exc:
                    invalid.append(f"{at}.property: {exc}")
                if not math.isfinite(p.above):
                    invalid.append(f"{at}.above: above must be a finite number")
                if p.compare is not None:
                    other = by_key.get(p.compare.device)
                    if other is None or other.override(self.cfg).hidden:
                        unresolved_compare.append(f"{at}.compare.device")
                    else:
                        try:
                            check_property(other, p.compare.property, ("numeric",), "property")
                            compare = CompareRef(device=other.id, property=p.compare.property)
                        except ValueError as exc:
                            invalid.append(f"{at}.compare.property: {exc}")
                panels.append(p.model_copy(update={"title": trim(p.title), "compare": compare}))
            rows[dev.id] = Entry(ov.hidden, ov.stale_after, tuple(panels))
            panel_count += len(panels)
        unresolved = [
            f"devices.{k}"
            for k, ov in self.cfg.devices.items()
            if holds_setting(ov) and k not in picked
        ]
        body = {
            "devices": len(rows),
            "panels": panel_count,
            "unresolved": sorted(unresolved),
            "unresolved_compare": sorted(unresolved_compare),
            "invalid": invalid,
        }
        return rows, body

    async def import_(self, actor: str) -> dict[str, Any]:
        async with self.lock:
            rows, body = self.plan_import()
            if body["invalid"]:
                raise DeviceSettingsError(
                    422, "config/zbui.yaml holds settings zbui would refuse; fix them first", body
                )
            await self._commit(rows, switch=True)
            await self.storage.audit(actor, "device_settings.import", None, body)
            return body

    # ------------------------------------------------------------ edits
    def _check(self, dev: Device) -> Entry:
        if not self.settings.database:
            raise DeviceSettingsError(409, SWITCH_FIRST)
        if not dev.in_catalog:
            raise DeviceSettingsError(409, "device is not in Zigbee2MQTT's device list")
        return self.settings.of(dev)

    @staticmethod
    def _refuse(fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except ValueError as exc:
            raise DeviceSettingsError(422, str(exc)) from None

    def _panel(self, dev: Device, body: dict[str, Any], pid: str) -> CyclesPanel:
        title = self._refuse(clean_title, body["title"])
        self._refuse(check_property, dev, body["property"], PANEL_TYPES, "property")
        above = self._refuse(check_above, body["above"])
        compare = None
        if body.get("compare") is not None:
            ref = body["compare"]
            other = self.registry.by_id.get(ref["device_id"])
            if other is None or not other.in_catalog or self.settings.hidden(other):
                raise DeviceSettingsError(
                    422,
                    f"compare.device_id: {ref['device_id']!r} is not the IEEE address of a "
                    "visible device in the device list",
                )
            self._refuse(check_property, other, ref["property"], ("numeric",), "compare.property")
            compare = CompareRef(device=other.id, property=ref["property"])
        return CyclesPanel(
            kind="cycles",
            id=pid,
            title=title,
            property=body["property"],
            above=above,
            compare=compare,
        )

    @staticmethod
    def _find(e: Entry, pid: str) -> int:
        i = next((i for i, p in enumerate(e.panels) if p.id == pid), None)
        if i is None:
            raise DeviceSettingsError(404, "panel not found")
        return i

    async def update_settings(self, actor: str, dev: Device, fields: dict[str, Any]) -> Entry:
        async with self.lock:
            e = self._check(dev)
            if not fields:
                raise DeviceSettingsError(
                    422, "nothing to change: give hidden, stale_after or both"
                )
            written: dict[str, Any] = {}
            if "hidden" in fields:
                if fields["hidden"] is None:
                    raise DeviceSettingsError(422, "hidden must be true or false")
                e = replace(e, hidden=fields["hidden"])
                written["hidden"] = fields["hidden"]
            if "stale_after" in fields:
                raw = fields["stale_after"]
                td = None if raw is None else self._refuse(parse_stale_after, raw)
                e = replace(e, stale_after=td)
                written["stale_after"] = int(td.total_seconds()) if td else None
            await self._commit({dev.id: e})
            await self.storage.audit(actor, "device.settings", dev.id, written)
            return e

    async def add_panel(self, actor: str, dev: Device, body: dict[str, Any]) -> CyclesPanel:
        async with self.lock:
            e = self._check(dev)
            if len(e.panels) >= MAX_PANELS:
                raise DeviceSettingsError(422, f"a device holds at most {MAX_PANELS} panels")
            title = self._refuse(clean_title, body["title"])
            pid = new_id(title, {p.id for p in e.panels}, fallback="panel")
            p = self._panel(dev, body, pid)
            await self._commit({dev.id: replace(e, panels=(*e.panels, p))})
            await self.storage.audit(
                actor, "device.panel.create", dev.id, p.model_dump(mode="json")
            )
            return p

    async def update_panel(
        self, actor: str, dev: Device, pid: str, body: dict[str, Any]
    ) -> CyclesPanel:
        async with self.lock:
            e = self._check(dev)
            i = self._find(e, pid)
            p = self._panel(dev, body, pid)
            panels = list(e.panels)
            panels[i] = p
            await self._commit({dev.id: replace(e, panels=tuple(panels))})
            await self.storage.audit(
                actor, "device.panel.update", dev.id, p.model_dump(mode="json")
            )
            return p

    async def delete_panel(self, actor: str, dev: Device, pid: str) -> None:
        async with self.lock:
            e = self._check(dev)
            self._find(e, pid)
            panels = tuple(p for p in e.panels if p.id != pid)
            await self._commit({dev.id: replace(e, panels=panels)})
            await self.storage.audit(actor, "device.panel.delete", dev.id, {"id": pid})

    async def order_panels(self, actor: str, dev: Device, ids: list[str]) -> None:
        async with self.lock:
            e = self._check(dev)
            by_id = {p.id: p for p in e.panels}
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                raise DeviceSettingsError(422, "ids must list every panel exactly once")
            await self._commit({dev.id: replace(e, panels=tuple(by_id[i] for i in ids))})
            await self.storage.audit(actor, "device.panel.order", dev.id, {"ids": ids})

    # ------------------------------------------------------------ commit
    async def _commit(self, changed: dict[str, Entry], *, switch: bool = False) -> None:
        await self.storage.save_device_settings(
            [_row(d, e) for d, e in changed.items()], switch=switch
        )
        self.settings.load({**self.settings.rows, **changed})
        await self.alerts.rescope()
        self.bus.publish("site", {})
