# SPDX-License-Identifier: Apache-2.0
"""Per-device settings in effect, from the config or from the database
(docs/specs/device-settings.md).

``DeviceSettings`` answers a device's ``hidden``, ``stale_after``, ``designation``
(docs/specs/chart-panel.md), ``card_properties`` (docs/specs/card-properties.md) and ``label``
(docs/specs/device-labels.md); a designation is its type's model, or the stored JSON when its type
is not installed (docs/specs/kind-add-ons.md). ``DeviceSettingsAdmin`` is the admin's write path for
them and for panels (docs/specs/location-panels.md), which follow the same switch: every change is
committed, and only then replaces what ``DeviceSettings`` and ``Panels`` answer.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from .config import DeviceOverride, Panel, SiteConfig, parse_duration
from .designations.kind import DesignationType
from .layout import new_id
from .panels import panel_of_row, panel_rows, raw_settings
from .properties import REPORTED
from .text import clean_text, trim

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .device_kinds import DeviceKinds
    from .layout import Locations
    from .panels.kind import PanelKind
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MAX_PANELS = 20  # in one location, or on the home page
MIN_STALE = timedelta(minutes=1)
MAX_STALE = timedelta(days=365)
SWITCH_FIRST = (
    "device settings come from config/sensable.yaml; switch with POST /api/v1/device-settings/import "
    "first"
)


def not_installed(kind: str) -> str:
    return f"This panel's kind, `{kind}`, is not installed."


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
    designation: Any = None  # its type's model, or the stored JSON when the type is not installed
    card_properties: tuple[str, ...] | None = None  # None: the card's automatic choice
    label: str | None = None  # None: the friendly name is shown


EMPTY = Entry()


def holds_setting(ov: DeviceOverride) -> bool:
    return ov.hidden or ov.stale_after is not None or ov.designation is not None or has_label(ov)


def has_label(ov: DeviceOverride) -> bool:
    """A file label blank after trimming is no label (docs/specs/device-labels.md)."""
    return bool(ov.label and trim(ov.label))


def file_label(ov: DeviceOverride) -> str | None:
    """The file's label as Sensable stores it; ``ValueError`` when ``clean_text`` refuses it."""
    return clean_text(ov.label, "label") if ov.label and has_label(ov) else None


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
        return Entry(ov.hidden, ov.stale_after, ov.designation, label=ov.label or None)

    def hidden(self, dev: Device) -> bool:
        return self.of(dev).hidden

    def label(self, dev: Device) -> str:
        """The name Sensable shows for the device."""
        return self.of(dev).label or dev.friendly_name

    def stored_label(self, dev: Device) -> str | None:
        return self.of(dev).label if self.database else None


def settings_row(device_id: str, e: Entry) -> dict[str, Any]:
    return {
        "device_id": device_id,
        "hidden": e.hidden,
        "stale_after_seconds": int(e.stale_after.total_seconds()) if e.stale_after else None,
        "designation": raw_designation(e.designation),
        "card_properties": list(e.card_properties) if e.card_properties is not None else None,
        "label": e.label,
    }


def raw_designation(d: Any) -> Any:
    return d.model_dump(mode="json") if isinstance(d, BaseModel) else d


def _entry(row: dict[str, Any], types: dict[str, DesignationType]) -> Entry:
    secs = row["stale_after_seconds"]
    d = row["designation"]
    t = types.get(d["kind"]) if isinstance(d, dict) else None
    card = row["card_properties"]
    return Entry(
        hidden=bool(row["hidden"]),
        stale_after=timedelta(seconds=secs) if secs is not None else None,
        designation=t.Model.model_validate(d) if t else d,
        card_properties=tuple(card) if card is not None else None,
        label=row["label"],
    )


CARD_TYPES = ("numeric", "binary", "enum")


def card_eligible(dev: Device, name: str) -> bool:
    """Whether a card may show the property: the device lists it, publishes it, and it is a
    numeric, binary or enum value (docs/specs/card-properties.md)."""
    p = dev.properties.get(name)
    return p is not None and bool(p.access & REPORTED) and p.type in CARD_TYPES


def panel_detail(p: Panel) -> dict[str, Any]:
    """A panel as the API writes it."""
    return {
        "kind": p.kind,
        "id": p.id,
        "location_id": p.location,
        "title": p.title,
        "settings": raw_settings(p),
    }


# ---------------------------------------------------------------- writer
class DeviceSettingsAdmin:
    """The admin's write path for per-device settings and panels.

    Panel writes and the switch take the ``Locations`` lock, then this one, so a panel's location
    cannot be deleted while the panel is written. This lock is ``kinds``' lock, so a device kind
    cannot be removed while a designation of it is written.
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
        kinds: DeviceKinds,
    ) -> None:
        self.cfg = cfg
        self.settings = settings
        self.storage = storage
        self.registry = registry
        self.alerts = alerts
        self.bus = bus
        self.locations = locations
        self.panels = locations.panels
        self.ctx = self.panels.ctx
        self.layout = locations.layout
        self.kinds = kinds
        self.lock = kinds.lock

    async def start(self) -> None:
        if await self.storage.device_settings_in_database():
            kinds, types = self.panels.kinds, self.ctx.types
            self.panels.load([panel_of_row(r, kinds) for r in await self.storage.load_panels()])
            self.settings.load(
                {
                    r["device_id"]: _entry(r, types)
                    for r in await self.storage.load_device_settings()
                }
            )
            if not await self.storage.device_labels_copied():
                await self._copy_labels()
            ovs = self.cfg.devices.values()
            hidden = sum(1 for o in ovs if o.hidden)
            stale = sum(1 for o in ovs if o.stale_after is not None)
            designated = sum(1 for o in ovs if o.designation is not None)
            labelled = sum(1 for o in ovs if has_label(o))
            if hidden or stale or designated or labelled:
                log.warning(
                    "config/sensable.yaml no longer sets per-device settings "
                    "(docs/specs/device-settings.md): its %d hidden, %d stale_after, "
                    "%d designation and %d label entries under devices are ignored",
                    hidden,
                    stale,
                    designated,
                    labelled,
                )
            if self.cfg.panels:
                log.warning(
                    "config/sensable.yaml no longer sets panels (docs/specs/location-panels.md): its "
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

    async def _copy_labels(self) -> None:
        """Copy the file's labels once, on an install switched before labels moved
        (docs/specs/device-labels.md, Behavior 4)."""
        rows: dict[str, Entry] = {}
        picked: set[str] = set()
        invalid: list[str] = []
        for dev in self.registry.by_id.values():
            if not dev.in_catalog:
                continue
            key = dev.config_key(self.cfg.devices)
            if key is None:
                continue
            ov = self.cfg.devices[key]
            if not has_label(ov):
                continue
            picked.add(key)
            try:
                label = file_label(ov)
            except ValueError as exc:
                invalid.append(f"devices.{key}.label: {exc}")
                continue
            rows[dev.id] = replace(self.settings.of(dev), label=label)
        unresolved = sorted(
            f"devices.{k}"
            for k, ov in self.cfg.devices.items()
            if has_label(ov) and k not in picked
        )
        if unresolved or invalid:
            log.warning(
                "device labels in config/sensable.yaml not copied into Sensable; set them on each "
                "device's page: %s",
                ", ".join(unresolved + invalid),
            )
        detail = {"copied": len(rows), "unresolved": unresolved, "invalid": invalid}
        await self.storage.copy_device_labels(
            [settings_row(d, e) for d, e in rows.items()], "sensable", detail
        )
        self.settings.load({**self.settings.rows, **rows})

    # ------------------------------------------------------------ switch
    def plan_import(self) -> tuple[dict[str, Entry], list[Panel], dict[str, Any]]:
        if self.settings.database:
            raise DeviceSettingsError(409, "device settings are already managed here")
        catalog = [d for d in self.registry.by_id.values() if d.in_catalog]
        rows: dict[str, Entry] = {}
        picked: set[str] = set()
        unresolved: list[str] = []
        unresolved_optional: list[str] = []
        invalid: list[str] = []
        for dev in catalog:
            key = dev.config_key(self.cfg.devices)
            if key is None:
                continue
            ov = self.cfg.devices[key]
            if not holds_setting(ov):
                continue
            picked.add(key)
            if ov.stale_after is not None:
                try:
                    check_stale_after(ov.stale_after)
                except ValueError as exc:
                    invalid.append(f"devices.{key}.stale_after: {exc}")
            d = ov.designation
            if d is not None:
                for msg in self.ctx.designation_type(d).check_config(dev, d):
                    invalid.append(f"devices.{key}.designation.{msg}")
            label = None
            try:
                label = file_label(ov)
            except ValueError as exc:
                invalid.append(f"devices.{key}.label: {exc}")
            rows[dev.id] = Entry(ov.hidden, ov.stale_after, d, label=label)
        unresolved += [
            f"devices.{k}"
            for k, ov in self.cfg.devices.items()
            if holds_setting(ov) and k not in picked
        ]
        per_location = Counter(p.location for p in self.cfg.panels)
        panels: list[Panel] = []
        for p in self.cfg.panels:
            at = f"panels.{p.id}"
            refused = len(invalid)
            try:
                clean_title(p.title)
            except ValueError as exc:
                invalid.append(f"{at}.title: {exc}")
            if per_location[p.location] > MAX_PANELS:
                where = "the home page" if p.location is None else "a location"
                invalid.append(f"{at}.location: {where} holds at most {MAX_PANELS} panels")
            got = self.panels.kinds[p.kind].copy(self.ctx, p.settings, at)
            unresolved += got.unresolved
            unresolved_optional += got.unresolved_optional
            invalid += got.invalid
            if got.settings is None or len(invalid) > refused:
                continue
            panels.append(p.model_copy(update={"title": trim(p.title), "settings": got.settings}))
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
                    422,
                    "config/sensable.yaml holds settings that would be refused; fix them first",
                    body,
                )
            await self.storage.save_device_settings(
                [settings_row(d, e) for d, e in rows.items()],
                panel_rows=panel_rows(panels),
                switch=True,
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
            raise DeviceSettingsError(409, "device is not in its transport's device list")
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
                    422,
                    "nothing to change: give hidden, stale_after, designation, card_properties, "
                    "label or several",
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
                given = fields["designation"]
                d = None
                if given is not None:
                    t = self.ctx.types[given.kind]
                    d = self._refuse(t.check, dev, given)
                    if t.kinded and d.device_kind not in self.kinds.names:
                        raise DeviceSettingsError(422, "designation.device_kind: no such kind")
                e = replace(e, designation=d)
                written["designation"] = raw_designation(d)
            if "card_properties" in fields:
                names = fields["card_properties"]
                stored = e.card_properties or ()
                bad = [n for n in names or () if n not in stored and not card_eligible(dev, n)]
                if bad:
                    raise DeviceSettingsError(
                        422,
                        f"card_properties: {', '.join(bad)} cannot be shown on this device's card",
                    )
                e = replace(e, card_properties=tuple(names) if names is not None else None)
                written["card_properties"] = names
            if "label" in fields:
                e = replace(e, label=fields["label"])
                written["label"] = fields["label"]
            await self.storage.save_device_settings([settings_row(dev.id, e)])
            self.settings.load({**self.settings.rows, dev.id: e})
            await self.alerts.rescope()
            self.bus.publish("site", {})
            await self.storage.audit(actor, "device.settings", dev.id, written)
            return e

    # ------------------------------------------------------------ panels
    def _location(self, loc_id: str | None) -> str | None:
        if loc_id is not None and self.layout.find(loc_id) is None:
            raise DeviceSettingsError(422, f"location_id: unknown location {loc_id!r}")
        return loc_id

    def _room(self, loc_id: str | None) -> None:
        if len(self.panels.of(loc_id)) >= MAX_PANELS:
            where = "the home page" if loc_id is None else "a location"
            raise DeviceSettingsError(
                422, f"location_id: {where} holds at most {MAX_PANELS} panels"
            )

    def _write(self, kind: PanelKind, given: Any, old: Any) -> Any:
        try:
            return kind.write(self.ctx, given, old)
        except ValueError as exc:
            raise DeviceSettingsError(422, f"settings.{exc}") from None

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
            settings = self._write(self.panels.kinds[body["kind"]], body["settings"], None)
            stored = self.panels.stored
            pid = new_id(title, {p.id for p in stored}, fallback="panel")
            p = Panel.model_construct(
                kind=body["kind"], id=pid, location=loc, title=title, settings=settings
            )
            await self._commit([*stored, p])
            await self.storage.audit(actor, "panel.create", pid, panel_detail(p))
            return p

    async def update_panel(self, actor: str, pid: str, body: dict[str, Any]) -> Panel:
        async with self.locations.lock, self.lock:
            self._need_database()
            old = self._find(pid)
            kind = self.panels.kinds[old.kind]  # the route answered 409 if not installed
            title = self._refuse(clean_title, body["title"])
            loc = self._location(body["location_id"])
            if loc != old.location:
                self._room(loc)
            settings = self._write(kind, body["settings"], old.settings)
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

    async def order_panels(self, actor: str, loc_id: str | None, ids: list[str]) -> None:
        """Orders a location's panels, or the home page's for ``loc_id`` None."""
        async with self.locations.lock, self.lock:
            self._need_database()
            if loc_id is not None and self.layout.find(loc_id) is None:
                raise DeviceSettingsError(404, "location not found")
            by_id = {p.id: p for p in self.panels.of(loc_id)}
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                where = "the home page" if loc_id is None else "the location"
                raise DeviceSettingsError(422, f"ids must list every panel of {where} exactly once")
            others = [x for x in self.panels.stored if x.location != loc_id]
            await self._commit([*others, *(by_id[i] for i in ids)])
            await self.storage.audit(actor, "panel.order", loc_id, {"ids": ids})

    async def _commit(self, panels: list[Panel]) -> None:
        await self.storage.save_panels(panel_rows(panels))
        self.panels.load(panels)
        self.bus.publish("site", {})
