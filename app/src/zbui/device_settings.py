# SPDX-License-Identifier: Apache-2.0
"""Per-device settings in effect, from the config or from the database (docs/specs/device-settings.md).

``DeviceSettings`` answers a device's ``hidden``, ``stale_after`` and ``designation``
(docs/specs/chart-panel.md). ``DeviceSettingsAdmin`` is the admin's write path for them and for
panels (docs/specs/location-panels.md), which follow the same switch: every change is
committed, and only then replaces what ``DeviceSettings`` and ``Panels`` answer.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections import Counter
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from .config import (
    ChartLine,
    ChartSettings,
    Designation,
    DeviceOverride,
    Panel,
    SiteConfig,
    parse_duration,
)
from .layout import new_id
from .panels import NUMERIC, panel_of_row, panel_rows
from .text import clean_text, trim

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .layout import Locations
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MAX_PANELS = 20  # in one location
MIN_STALE = timedelta(minutes=1)
MAX_STALE = timedelta(days=365)
DESIGNATION_TYPES = ("numeric", "binary")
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
    designation: Designation | None = None


EMPTY = Entry()


def holds_setting(ov: DeviceOverride) -> bool:
    return ov.hidden or ov.stale_after is not None or ov.designation is not None


# ---------------------------------------------------------------- validation
def clean_title(raw: str) -> str:
    return clean_text(raw, "title")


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


def check_above(above: float, field: str) -> float:
    if not math.isfinite(above):
        raise ValueError(f"{field} must be a finite number")
    return above


class ChartRules:
    """The rules a chart's lines must hold together, checked line by line in order: no line
    repeats an earlier one, and at most two distinct units, a property with none counting as
    one of its own."""

    def __init__(self) -> None:
        self.units: list[str | None] = []
        self.seen: set[tuple[str, str]] = set()

    def add(self, field: str, ref: str, dev: Device | None, prop: str) -> None:
        """``dev`` is the known device ``ref`` names, or None."""
        key = (dev.id if dev else ref, prop)
        if key in self.seen:
            raise ValueError(f"{field}: repeats an earlier line")
        self.seen.add(key)
        spec = dev.properties.get(prop) if dev else None
        if spec is None or spec.type not in NUMERIC:
            return
        if spec.unit not in self.units:
            if len(self.units) == 2:
                raise ValueError(f"{field}: a chart's lines have at most two units")
            self.units.append(spec.unit)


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
        return Entry(ov.hidden, ov.stale_after, ov.designation)

    def hidden(self, dev: Device) -> bool:
        return self.of(dev).hidden


def _row(device_id: str, e: Entry) -> dict[str, Any]:
    return {
        "device_id": device_id,
        "hidden": e.hidden,
        "stale_after_seconds": int(e.stale_after.total_seconds()) if e.stale_after else None,
        "designation": e.designation.model_dump(mode="json") if e.designation else None,
    }


def _entry(row: dict[str, Any]) -> Entry:
    secs = row["stale_after_seconds"]
    return Entry(
        hidden=bool(row["hidden"]),
        stale_after=timedelta(seconds=secs) if secs is not None else None,
        designation=Designation.model_validate(row["designation"])
        if row["designation"] is not None
        else None,
    )


def panel_detail(p: Panel) -> dict[str, Any]:
    """A panel as the API writes it."""
    return {
        "kind": p.kind,
        "id": p.id,
        "location_id": p.location,
        "title": p.title,
        "settings": p.settings.model_dump(mode="json"),
    }


# ---------------------------------------------------------------- writer
class DeviceSettingsAdmin:
    """The admin's write path for per-device settings and panels.

    Panel writes and the switch take the ``Locations`` lock, then this one, so a panel's location
    cannot be deleted while the panel is written.
    """

    def __init__(
        self,
        cfg: SiteConfig,
        settings: DeviceSettings,
        storage: Storage,
        registry: Registry,
        alerts: AlertEngine,
        bus: Bus,
        locations: Locations,
    ) -> None:
        self.cfg = cfg
        self.settings = settings
        self.storage = storage
        self.registry = registry
        self.alerts = alerts
        self.bus = bus
        self.locations = locations
        self.panels = locations.panels
        self.layout = locations.layout
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        if await self.storage.device_settings_in_database():
            self.panels.load([panel_of_row(r) for r in await self.storage.load_panels()])
            self.settings.load(
                {r["device_id"]: _entry(r) for r in await self.storage.load_device_settings()}
            )
            ovs = self.cfg.devices.values()
            hidden = sum(1 for o in ovs if o.hidden)
            stale = sum(1 for o in ovs if o.stale_after is not None)
            designated = sum(1 for o in ovs if o.designation is not None)
            if hidden or stale or designated:
                log.warning(
                    "config/zbui.yaml no longer sets per-device settings "
                    "(docs/specs/device-settings.md): its %d hidden, %d stale_after and "
                    "%d designation entries under devices are ignored",
                    hidden,
                    stale,
                    designated,
                )
            if self.cfg.panels:
                log.warning(
                    "config/zbui.yaml no longer sets panels (docs/specs/location-panels.md): its "
                    "%d panels are ignored",
                    len(self.cfg.panels),
                )
        for p in self.panels.all():
            if not self.panels.placed(p):
                log.warning(
                    "panel %r names location %r, which does not exist; it is shown on no "
                    "location until it is moved",
                    p.id,
                    p.location,
                )

    # ------------------------------------------------------------ switch
    def plan_import(self) -> tuple[dict[str, Entry], list[Panel], dict[str, Any]]:
        if self.settings.database:
            raise DeviceSettingsError(409, "device settings are already managed in zbui")
        catalog = [d for d in self.registry.by_id.values() if d.in_catalog]
        by_key = {k: d for d in catalog for k in (d.id, d.friendly_name)}
        rows: dict[str, Entry] = {}
        picked: set[str] = set()
        unresolved: list[str] = []
        unresolved_optional: list[str] = []
        invalid: list[str] = []
        for dev in catalog:
            key = dev.friendly_name if dev.friendly_name in self.cfg.devices else dev.id
            ov = self.cfg.devices.get(key)
            if ov is None or not holds_setting(ov):
                continue
            picked.add(key)
            if ov.stale_after is not None:
                try:
                    check_stale_after(ov.stale_after)
                except ValueError as exc:
                    invalid.append(f"devices.{key}.stale_after: {exc}")
            d = ov.designation
            if d is not None:
                try:
                    check_property(dev, d.property, DESIGNATION_TYPES, "property")
                except ValueError as exc:
                    invalid.append(f"devices.{key}.designation.property: {exc}")
            rows[dev.id] = Entry(ov.hidden, ov.stale_after, d)
        unresolved += [
            f"devices.{k}"
            for k, ov in self.cfg.devices.items()
            if holds_setting(ov) and k not in picked
        ]
        per_location = Counter(p.location for p in self.cfg.panels)
        panels: list[Panel] = []
        for p in self.cfg.panels:
            at = f"panels.{p.id}"
            st = p.settings
            refused = len(invalid)
            try:
                clean_title(p.title)
            except ValueError as exc:
                invalid.append(f"{at}.title: {exc}")
            if per_location[p.location] > MAX_PANELS:
                invalid.append(f"{at}.location: a location holds at most {MAX_PANELS} panels")
            rules = ChartRules()
            lines = []
            for n, ln in enumerate(st.lines):
                field = f"{at}.settings.lines.{n}"
                target = by_key.get(ln.device)
                if target is None:
                    unresolved_optional.append(f"{field}.device")
                    continue
                try:
                    check_property(target, ln.property, NUMERIC, "property")
                except ValueError as exc:
                    invalid.append(f"{field}.property: {exc}")
                try:
                    rules.add(field, target.id, target, ln.property)
                except ValueError as exc:
                    invalid.append(str(exc))
                lines.append(ln.model_copy(update={"device": target.id}))
            shade: list[str] = []
            for n, ref in enumerate(st.shade):
                target = by_key.get(ref)
                if target is None:
                    unresolved_optional.append(f"{at}.settings.shade.{n}")
                elif target.id in shade:
                    invalid.append(f"{at}.settings.shade.{n}: repeats an earlier entry")
                else:
                    shade.append(target.id)
            if not lines:
                unresolved.append(f"{at}.settings.lines")
                continue
            if len(invalid) > refused:
                continue
            copied = ChartSettings(lines=lines, shade=shade)
            panels.append(p.model_copy(update={"title": trim(p.title), "settings": copied}))
        body = {
            "devices": len(rows),
            "panels": len(panels),
            "unresolved": sorted(unresolved),
            "unresolved_optional": sorted(unresolved_optional),
            "invalid": invalid,
        }
        return rows, panels, body

    async def import_(self, actor: str) -> dict[str, Any]:
        async with self.locations.lock, self.lock:
            rows, panels, body = self.plan_import()
            if body["invalid"]:
                raise DeviceSettingsError(
                    422, "config/zbui.yaml holds settings zbui would refuse; fix them first", body
                )
            await self.storage.save_device_settings(
                [_row(d, e) for d, e in rows.items()], panel_rows=panel_rows(panels), switch=True
            )
            self.panels.load(panels)
            self.settings.load(rows)
            await self.alerts.rescope()
            self.bus.publish("site", {})
            await self.storage.audit(actor, "device_settings.import", None, body)
            return body

    # ------------------------------------------------------------ settings
    def _need_database(self) -> None:
        if not self.settings.database:
            raise DeviceSettingsError(409, SWITCH_FIRST)

    def _check(self, dev: Device) -> Entry:
        self._need_database()
        if not dev.in_catalog:
            raise DeviceSettingsError(409, "device is not in Zigbee2MQTT's device list")
        return self.settings.of(dev)

    @staticmethod
    def _refuse(fn: Any, *args: Any) -> Any:
        try:
            return fn(*args)
        except ValueError as exc:
            raise DeviceSettingsError(422, str(exc)) from None

    async def update_settings(self, actor: str, dev: Device, fields: dict[str, Any]) -> Entry:
        async with self.lock:
            e = self._check(dev)
            if not fields:
                raise DeviceSettingsError(
                    422, "nothing to change: give hidden, stale_after, designation or several"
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
            if "designation" in fields:
                raw = fields["designation"]
                d = None if raw is None else self._refuse(self._designation, dev, raw)
                e = replace(e, designation=d)
                written["designation"] = d.model_dump(mode="json") if d else None
            await self.storage.save_device_settings([_row(dev.id, e)])
            self.settings.load({**self.settings.rows, dev.id: e})
            await self.alerts.rescope()
            self.bus.publish("site", {})
            await self.storage.audit(actor, "device.settings", dev.id, written)
            return e

    # ------------------------------------------------------------ panels
    def _visible(self, ref: str, field: str) -> Device:
        dev = self.registry.by_id.get(ref)
        if dev is None or not dev.in_catalog or self.settings.hidden(dev):
            raise DeviceSettingsError(
                422,
                f"{field}: {ref!r} is not the IEEE address of a visible device in the device list",
            )
        return dev

    def _location(self, loc_id: str) -> str:
        if self.layout.find(loc_id) is None:
            raise DeviceSettingsError(422, f"location_id: unknown location {loc_id!r}")
        return loc_id

    def _room(self, loc_id: str) -> None:
        if len(self.panels.of(loc_id)) >= MAX_PANELS:
            raise DeviceSettingsError(
                422, f"location_id: a location holds at most {MAX_PANELS} panels"
            )

    @staticmethod
    def _designation(dev: Device, raw: dict[str, Any]) -> Designation:
        try:
            name = clean_text(raw["name"], "name")
        except ValueError as exc:
            raise ValueError(f"designation.name: {exc}") from None
        check_property(dev, raw["property"], DESIGNATION_TYPES, "designation.property")
        above = check_above(raw["above"], "designation.above")
        return Designation(kind=raw["kind"], name=name, property=raw["property"], above=above)

    def _settings(self, raw: dict[str, Any], old: ChartSettings | None = None) -> ChartSettings:
        """Chart settings from a write. An entry equal to one ``old`` holds is kept even while
        it is unavailable; every other entry must be available."""
        held = {(x.device, x.property) for x in old.lines} if old else set()
        rules = ChartRules()
        lines = []
        for n, ln in enumerate(raw["lines"]):
            field = f"settings.lines.{n}"
            if (ln["device"], ln["property"]) in held:
                dev = self.registry.by_id.get(ln["device"])
            else:
                dev = self._visible(ln["device"], f"{field}.device")
                self._refuse(check_property, dev, ln["property"], NUMERIC, f"{field}.property")
            label = ln.get("label")
            if label is not None:
                try:
                    label = clean_text(label, "label")
                except ValueError as exc:
                    raise DeviceSettingsError(422, f"{field}.label: {exc}") from None
            self._refuse(rules.add, field, ln["device"], dev, ln["property"])
            lines.append(ChartLine(device=ln["device"], property=ln["property"], label=label))
        shade: list[str] = []
        for n, ref in enumerate(raw["shade"]):
            field = f"settings.shade.{n}"
            if ref in shade:
                raise DeviceSettingsError(422, f"{field}: repeats an earlier entry")
            if old is None or ref not in old.shade:
                dev = self._visible(ref, field)
                if self.settings.of(dev).designation is None:
                    raise DeviceSettingsError(422, f"{field}: {ref!r} carries no designation")
            shade.append(ref)
        return ChartSettings(lines=lines, shade=shade)

    def _find(self, pid: str) -> Panel:
        p = self.panels.get(pid)
        if p is None:
            raise DeviceSettingsError(404, "panel not found")
        return p

    async def add_panel(self, actor: str, body: dict[str, Any]) -> Panel:
        async with self.locations.lock, self.lock:
            self._need_database()
            title = self._refuse(clean_title, body["title"])
            loc = self._location(body["location_id"])
            self._room(loc)
            settings = self._settings(body["settings"])
            stored = self.panels.stored
            pid = new_id(title, {p.id for p in stored}, fallback="panel")
            p = Panel(kind=body["kind"], id=pid, location=loc, title=title, settings=settings)
            await self._commit([*stored, p])
            await self.storage.audit(actor, "panel.create", pid, panel_detail(p))
            return p

    async def update_panel(self, actor: str, pid: str, body: dict[str, Any]) -> Panel:
        async with self.locations.lock, self.lock:
            self._need_database()
            old = self._find(pid)
            title = self._refuse(clean_title, body["title"])
            loc = self._location(body["location_id"])
            if loc != old.location:
                self._room(loc)
            settings = self._settings(body["settings"], old.settings)
            p = old.model_copy(update={"location": loc, "title": title, "settings": settings})
            stored = self.panels.stored
            if loc == old.location:
                panels = [p if x.id == pid else x for x in stored]
            else:
                panels = [*(x for x in stored if x.id != pid), p]
            await self._commit(panels)
            detail = {k: v for k, v in panel_detail(p).items() if k not in ("kind", "id")}
            await self.storage.audit(actor, "panel.update", pid, detail)
            return p

    async def delete_panel(self, actor: str, pid: str) -> None:
        async with self.locations.lock, self.lock:
            self._need_database()
            self._find(pid)
            await self._commit([x for x in self.panels.stored if x.id != pid])
            await self.storage.audit(actor, "panel.delete", pid, None)

    async def order_panels(self, actor: str, loc_id: str, ids: list[str]) -> None:
        async with self.locations.lock, self.lock:
            self._need_database()
            if self.layout.find(loc_id) is None:
                raise DeviceSettingsError(404, "location not found")
            by_id = {p.id: p for p in self.panels.of(loc_id)}
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                raise DeviceSettingsError(
                    422, "ids must list every panel of the location exactly once"
                )
            others = [x for x in self.panels.stored if x.location != loc_id]
            await self._commit([*others, *(by_id[i] for i in ids)])
            await self.storage.audit(actor, "panel.order", loc_id, {"ids": ids})

    async def _commit(self, panels: list[Panel]) -> None:
        await self.storage.save_panels(panel_rows(panels))
        self.panels.load(panels)
        self.bus.publish("site", {})
