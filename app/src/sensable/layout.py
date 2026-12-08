# SPDX-License-Identifier: Apache-2.0
"""Locations in effect, from the config or from the database (docs/adr/0017-manage-locations-from-the-zbui-ui.md).

``Layout`` answers which locations exist, in order, and where a device is. ``Locations`` is
the admin's write path: every change takes one lock, is committed, and only then replaces what
``Layout`` answers.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any

from .config import Location, SiteConfig
from .slug import slug
from .text import CONTROL, trim

if TYPE_CHECKING:
    from .alerts import AlertEngine
    from .bus import Bus
    from .panels import Panels
    from .registry import Device, Registry
    from .storage.repo import Storage

log = logging.getLogger(__name__)

MAX_NAME = 60
MAX_LOCATIONS = 200  # the cap on a user's muted_locations
SWITCH_FIRST = (
    "locations come from config/sensable.yaml; switch with POST /api/v1/locations/import first"
)


class LocationError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def clean_location_name(raw: str) -> str:
    """The trimmed name, or ``ValueError`` saying why it can't be a location name."""
    name = trim(raw)
    if not name:
        raise ValueError("name must not be empty")
    if len(name) > MAX_NAME:
        raise ValueError(f"name must be at most {MAX_NAME} characters")
    if CONTROL.search(name):
        raise ValueError("name must not contain control characters")
    return name


def new_id(name: str, taken: set[str], fallback: str = "location") -> str:
    base = slug(name, fallback)
    if base not in taken:
        return base
    n = 2
    while f"{base}-{n}" in taken:
        n += 1
    return f"{base}-{n}"


class Layout:
    def __init__(self, cfg: SiteConfig) -> None:
        self.cfg = cfg
        self.database = False
        self._locs: list[Location] = []
        self._assign: dict[str, str] = {}

    def load(self, locs: list[dict[str, Any]], assign: dict[str, str]) -> None:
        self.database = True
        self._locs = [Location(**x) for x in locs]
        self._assign = dict(assign)

    @property
    def source(self) -> str:
        return "database" if self.database else "config"

    @property
    def locations(self) -> list[Location]:
        return self._locs if self.database else self.cfg.locations

    @property
    def assignments(self) -> dict[str, str]:
        return dict(self._assign)

    def find(self, loc_id: str | None) -> Location | None:
        return next((x for x in self.locations if x.id == loc_id), None)

    def location_of(self, dev: Device) -> str | None:
        if self.database:
            return self._assign.get(dev.id)
        return dev.override(self.cfg).location

    def ancestors(self, loc_id: str | None) -> set[str]:
        parent = {x.id: x.parent for x in self.locations}
        out: set[str] = set()
        while loc_id and loc_id not in out:
            out.add(loc_id)
            loc_id = parent.get(loc_id)
        return out


def _rows(locs: list[Location]) -> list[dict[str, Any]]:
    return [x.model_dump() for x in locs]


class Locations:
    """The admin's write path for locations and device assignments."""

    def __init__(
        self,
        cfg: SiteConfig,
        layout: Layout,
        storage: Storage,
        registry: Registry,
        alerts: AlertEngine,
        bus: Bus,
        panels: Panels,
    ) -> None:
        self.cfg = cfg
        self.layout = layout
        self.storage = storage
        self.registry = registry
        self.alerts = alerts
        self.bus = bus
        self.panels = panels
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        if not await self.storage.locations_in_database():
            return
        self.layout.load(*await self.storage.load_locations())
        dev_locs = sum(1 for d in self.cfg.devices.values() if d.location)
        if self.cfg.locations or dev_locs:
            role = (
                "are ignored"
                if self.alerts.conf.database
                else "serve only as the ids the file's alert rules may name"
            )
            log.warning(
                "config/sensable.yaml no longer sets locations (ADR-0017): its %d locations %s, and "
                "its %d device locations are ignored",
                len(self.cfg.locations),
                role,
                dev_locs,
            )
        for r in [] if self.alerts.conf.database else self.cfg.alerts.rules:
            if r.match.location and self.layout.find(r.match.location) is None:
                log.error(
                    "rule %r matches location %r, which does not exist; locations are managed "
                    "in Sensable, and the rule matches no device until one with that id is created",
                    r.id,
                    r.match.location,
                )

    # ------------------------------------------------------------ switch
    def plan_import(self) -> tuple[list[Location], dict[str, str], dict[str, Any]]:
        if self.layout.database:
            raise LocationError(409, "locations are already managed here")
        if len(self.cfg.locations) > MAX_LOCATIONS:
            raise LocationError(422, f"at most {MAX_LOCATIONS} locations")
        locs, bad = [], []
        for x in self.cfg.locations:
            try:
                locs.append(Location(id=x.id, name=clean_location_name(x.name), parent=x.parent))
            except ValueError:
                bad.append(x.id)
        if bad:
            raise LocationError(
                422,
                f"location names must be 1 to {MAX_NAME} characters with no control "
                f"characters: {', '.join(bad)}",
            )
        catalog = [d for d in self.registry.by_id.values() if d.in_catalog]
        assign = {}
        for d in catalog:
            loc = d.override(self.cfg).location
            if loc:
                assign[d.id] = loc
        known = {k for d in catalog for k in (d.id, d.friendly_name)}
        unresolved = [k for k, ov in self.cfg.devices.items() if ov.location and k not in known]
        body = {"locations": len(locs), "devices": len(assign), "unresolved": unresolved}
        return locs, assign, body

    async def import_(self, actor: str) -> dict[str, Any]:
        async with self.lock:
            locs, assign, body = self.plan_import()
            await self._commit(locs, assign, switch=True)
            await self.storage.audit(actor, "location.import", None, body)
            return body

    # ------------------------------------------------------------ edits
    def _need_database(self) -> None:
        if not self.layout.database:
            raise LocationError(409, SWITCH_FIRST)

    def _get(self, loc_id: str) -> Location:
        loc = self.layout.find(loc_id)
        if loc is None:
            raise LocationError(404, "location not found")
        return loc

    def _check_parent(self, loc_id: str | None, parent: str | None) -> None:
        if parent is None:
            return
        if self.layout.find(parent) is None:
            raise LocationError(422, f"unknown parent {parent!r}")
        if loc_id is not None and loc_id in self.layout.ancestors(parent):
            raise LocationError(422, "a location cannot be its own parent or a descendant's child")

    @staticmethod
    def _name(raw: str) -> str:
        try:
            return clean_location_name(raw)
        except ValueError as exc:
            raise LocationError(422, str(exc)) from None

    async def create(self, actor: str, raw_name: str, parent: str | None) -> Location:
        async with self.lock:
            self._need_database()
            name = self._name(raw_name)
            locs = self.layout.locations
            if len(locs) >= MAX_LOCATIONS:
                raise LocationError(422, f"at most {MAX_LOCATIONS} locations")
            self._check_parent(None, parent)
            loc = Location(id=new_id(name, {x.id for x in locs}), name=name, parent=parent)
            await self._commit([*locs, loc], self.layout.assignments)
            await self.storage.audit(
                actor, "location.create", loc.id, {"name": name, "parent": parent}
            )
            return loc

    async def update(self, actor: str, loc_id: str, fields: dict[str, Any]) -> Location:
        async with self.lock:
            self._need_database()
            old = self._get(loc_id)
            if not fields:
                raise LocationError(422, "nothing to change: give name, parent or both")
            written: dict[str, Any] = {}
            if "name" in fields:
                written["name"] = self._name(fields["name"])
            if "parent" in fields:
                self._check_parent(loc_id, fields["parent"])
                written["parent"] = fields["parent"]
            new = old.model_copy(update=written)
            locs = [new if x.id == loc_id else x for x in self.layout.locations]
            await self._commit(locs, self.layout.assignments)
            await self.storage.audit(actor, "location.update", loc_id, written)
            return new

    async def reorder(self, actor: str, ids: list[str]) -> None:
        async with self.lock:
            self._need_database()
            by_id = {x.id: x for x in self.layout.locations}
            if len(ids) != len(by_id) or set(ids) != set(by_id):
                raise LocationError(422, "ids must list every location exactly once")
            await self._commit([by_id[i] for i in ids], self.layout.assignments)
            await self.storage.audit(actor, "location.order", None, {"ids": ids})

    async def delete(self, actor: str, loc_id: str) -> None:
        async with self.lock:
            self._need_database()
            self._get(loc_id)
            locs = self.layout.locations
            if any(x.parent == loc_id for x in locs):
                raise LocationError(409, "location has child locations; move or delete them first")
            rules = self.alerts.conf.naming(loc_id)
            if rules:
                where = (
                    "alert rules"
                    if self.alerts.conf.database
                    else "config/sensable.yaml alert rules"
                )
                raise LocationError(409, f"{where} match this location: {', '.join(rules)}")
            named = [p.id for p in self.panels.all() if p.location == loc_id]
            if named and self.panels.database:
                raise LocationError(409, "location has panels; move or delete them first")
            if named:
                raise LocationError(
                    409, f"config/sensable.yaml panels name this location: {', '.join(named)}"
                )
            assign = {d: v for d, v in self.layout.assignments.items() if v != loc_id}
            await self._commit([x for x in locs if x.id != loc_id], assign)
            await self.storage.audit(actor, "location.delete", loc_id, None)

    async def move(self, actor: str, dev: Device, loc_id: str | None) -> None:
        async with self.lock:
            self._need_database()
            if loc_id is not None and self.layout.find(loc_id) is None:
                raise LocationError(422, f"unknown location {loc_id!r}")
            if not dev.in_catalog:
                raise LocationError(409, "device is not in Zigbee2MQTT's device list")
            assign = self.layout.assignments
            if loc_id is None:
                assign.pop(dev.id, None)
            else:
                assign[dev.id] = loc_id
            await self._commit(self.layout.locations, assign)
            await self.storage.audit(actor, "device.location", dev.id, {"location": loc_id})

    # ------------------------------------------------------------ commit
    async def _commit(
        self, locs: list[Location], assign: dict[str, str], *, switch: bool = False
    ) -> None:
        await self.storage.save_locations(_rows(locs), assign, switch=switch)
        self.layout.load(_rows(locs), assign)
        await self.alerts.rescope()
        self.bus.publish("site", {})
