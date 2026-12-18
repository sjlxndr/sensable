# SPDX-License-Identifier: Apache-2.0
"""Site settings (docs/specs/site-settings.md): the defaults each user's preferences start from and
how the installed app presents itself, which have no `config/sensable.yaml` key and take the
built-in values until stored; and the site's name, time zone and location (docs/specs/site-area.md,
docs/specs/scheduled-events.md) and its temperature unit and retention
(docs/specs/units-retention.md), which the file sets until an admin moves each area into Sensable;
and the app's own name (docs/specs/app-name.md), which only the file sets and the database keeps.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import struct
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from .bus import Bus
from .config import SiteConfig, fmt_duration, parse_duration
from .push import DEFAULT_PREFS
from .schedule import Basis
from .storage.repo import SITE_LOCATION_KEY, SITE_SOURCE_KEY, UNITS_RETENTION_SOURCE_KEY, Storage

log = logging.getLogger(__name__)

# The preferences a site default exists for; mutes and units have none.
DEFAULT_KEYS = {
    "push": ("enabled", "min_severity", "resolved", "sticky_critical"),
    "display": ("theme", "clock", "range_hours"),
}
LOCATION_KEYS = ("latitude", "longitude")
BRANDING = {"description": "Sensor monitoring and alerts", "theme_color": "#0f1416"}
DEFAULT_APP_NAME = "Sensable"
# The app icons by name and size in pixels (docs/specs/app-icons.md), and the built-in files.
ICON_SIZES = {"icon_192": 192, "icon_512": 512, "maskable_512": 512, "apple_180": 180}
BUILT_IN_ICONS = {
    "icon_192": "/icons/icon-192.png",
    "icon_512": "/icons/icon-512.png",
    "maskable_512": "/icons/icon-maskable-512.png",
    "apple_180": "/icons/apple-touch-icon.png",
}
ICON_BYTES = 512 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def built_in_defaults() -> dict[str, dict[str, Any]]:
    return {g: {k: DEFAULT_PREFS[g][k] for k in keys} for g, keys in DEFAULT_KEYS.items()}


SWITCH_FIRST = (
    "the name, time zone and location are set in config/sensable.yaml; move them here first"
)
UNITS_RETENTION_FIRST = (
    "the temperature unit and retention are set in config/sensable.yaml; move them here first"
)


class SiteSettingsError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def check_icon(name: str, data: bytes) -> None:
    """Refuse an icon that is too large, is not a PNG, or is not its name's size; the header
    only, never a decode (docs/specs/app-icons.md, Threat model)."""
    if len(data) > ICON_BYTES:
        raise SiteSettingsError(422, f"{name} is over 512 KiB; pick a simpler image")
    if not data.startswith(PNG_SIGNATURE) or len(data) < 24 or data[12:16] != b"IHDR":
        raise SiteSettingsError(422, f"{name} is not a PNG")
    width, height = struct.unpack(">II", data[16:24])
    size = ICON_SIZES[name]
    if (width, height) != (size, size):
        raise SiteSettingsError(422, f"{name} is {width}x{height} pixels; it must be {size}x{size}")


def icon_path(name: str, data: bytes) -> str:
    return f"/icons/site/{name}-{hashlib.sha256(data).hexdigest()[:16]}.png"


class SiteSettings:
    """The values in force. Every change takes ``lock``."""

    def __init__(self, storage: Storage, bus: Bus, cfg: SiteConfig) -> None:
        self.storage = storage
        self.bus = bus
        self.cfg = cfg
        self.app_name = DEFAULT_APP_NAME
        self.user_defaults = built_in_defaults()
        self.branding = dict(BRANDING)
        self.icons: dict[str, bytes] = {}
        self.site = {"name": cfg.site.name, "timezone": cfg.site.timezone}
        self.location = {"latitude": cfg.site.latitude, "longitude": cfg.site.longitude}
        self.site_database = False
        self.units = {"temperature": cfg.units.temperature}
        self.retention = {
            "raw_messages": fmt_duration(cfg.retention.raw_messages),
            "readings": fmt_duration(cfg.retention.readings),
        }
        self.units_retention_database = False
        self.lock = asyncio.Lock()
        # Called after a change to the site's time zone or location, under no lock.
        self.listeners: list[Callable[[], Awaitable[None]]] = []

    @property
    def has_location(self) -> bool:
        return self.location["latitude"] is not None

    def basis(self) -> Basis:
        """What the site's scheduled events are computed from."""
        return Basis(self.site["timezone"], self.location["latitude"], self.location["longitude"])

    @property
    def site_source(self) -> str:
        return "database" if self.site_database else "config"

    @property
    def units_retention_source(self) -> str:
        return "database" if self.units_retention_database else "config"

    def retention_periods(self) -> tuple[timedelta, timedelta]:
        """How long raw messages and readings are kept, as `Storage.prune` takes them."""
        r = self.retention
        return parse_duration(r["raw_messages"]), parse_duration(r["readings"])

    async def start(self) -> None:
        self.icons = await self.storage.load_site_icons()
        stored = await self.storage.load_site_settings()
        self.app_name = stored.get("app_name", DEFAULT_APP_NAME)
        if self.cfg.app_name is not None and stored.get("app_name") != self.cfg.app_name:
            await self.storage.save_site_settings(
                {"app_name": self.cfg.app_name},
                [("config/sensable.yaml", "app_name.set", None, {"value": self.cfg.app_name})],
            )
            self.app_name = self.cfg.app_name
        if (d := stored.get("user_defaults")) is not None:
            self.user_defaults = {g: {**v, **d.get(g, {})} for g, v in built_in_defaults().items()}
        if (b := stored.get("branding")) is not None:
            self.branding = {**BRANDING, **b}
        if stored.get(SITE_SOURCE_KEY) == "database":
            self.site = dict(stored["site"])
            self.location = dict(stored.get(SITE_LOCATION_KEY) or dict.fromkeys(LOCATION_KEYS))
            self.site_database = True
            if "site" in self.cfg.model_fields_set:
                log.warning(
                    "ignoring site in config/sensable.yaml: the name, time zone and location are "
                    "set in Sensable "
                    "(docs/specs/site-area.md)"
                )
        if stored.get(UNITS_RETENTION_SOURCE_KEY) == "database":
            self.units = dict(stored["units"])
            self.retention = dict(stored["retention"])
            self.units_retention_database = True
            ignored = [k for k in ("units", "retention") if k in self.cfg.model_fields_set]
            if ignored:
                log.warning(
                    "ignoring %s in config/sensable.yaml: the temperature unit and retention are "
                    "set in Sensable (docs/specs/units-retention.md)",
                    " and ".join(ignored),
                )

    def values(self) -> dict[str, Any]:
        return {
            "user_defaults": {g: dict(v) for g, v in self.user_defaults.items()},
            "branding": dict(self.branding),
            "site": {**self.site, **self.location},
            "site_source": self.site_source,
            "units": dict(self.units),
            "retention": dict(self.retention),
            "units_retention_source": self.units_retention_source,
            "icons": self.icons_in_force(),
        }

    def icon_urls(self) -> dict[str, str]:
        if not self.icons:
            return dict(BUILT_IN_ICONS)
        return {name: icon_path(name, data) for name, data in self.icons.items()}

    def icons_in_force(self) -> dict[str, Any]:
        return {"source": "uploaded" if self.icons else "built-in", "urls": self.icon_urls()}

    def icon_file(self, path: str) -> bytes | None:
        """The stored icon served at ``path``, or None."""
        for name, data in self.icons.items():
            if icon_path(name, data) == path:
                return data
        return None

    async def set_icons(self, actor: str, icons: dict[str, bytes]) -> None:
        """Replace the icon set (docs/specs/app-icons.md, Behavior 3); every icon is checked
        before anything is written."""
        for name, data in icons.items():
            check_icon(name, data)
        async with self.lock:
            if icons == self.icons:
                return
            sha = {name: hashlib.sha256(data).hexdigest() for name, data in icons.items()}
            await self.storage.save_site_icons(
                icons, (actor, "site_settings.icons", "icons", {"sha256": sha})
            )
            self.icons = dict(icons)
            self.bus.publish("site", {})

    async def reset_icons(self, actor: str) -> None:
        """Put the built-in set back (docs/specs/app-icons.md, Behavior 4)."""
        async with self.lock:
            if not self.icons:
                return
            await self.storage.save_site_icons(
                {}, (actor, "site_settings.icons", "icons", {"reset": True})
            )
            self.icons = {}
            self.bus.publish("site", {})

    def plan_import(self) -> dict[str, Any]:
        if self.site_database:
            raise SiteSettingsError(
                409, "the name, time zone and location are already managed here"
            )
        return {**self.site, **self.location}

    async def import_(self, actor: str) -> dict[str, Any]:
        async with self.lock:
            values = self.plan_import()
            rows: dict[str, Any] = {"site": dict(self.site)}
            if self.has_location:
                rows[SITE_LOCATION_KEY] = dict(self.location)
            await self.storage.save_site_settings(
                rows, [(actor, "site.import", None, values)], switch=SITE_SOURCE_KEY
            )
            self.site_database = True
            self.bus.publish("site", {})
            return values

    def plan_units_retention_import(self) -> dict[str, dict[str, str]]:
        if self.units_retention_database:
            raise SiteSettingsError(409, "the temperature unit and retention are already set here")
        return {"units": dict(self.units), "retention": dict(self.retention)}

    async def import_units_retention(self, actor: str) -> dict[str, dict[str, str]]:
        async with self.lock:
            values = self.plan_units_retention_import()
            await self.storage.save_site_settings(
                values,
                [(actor, "units_retention.import", None, values)],
                switch=UNITS_RETENTION_SOURCE_KEY,
            )
            self.units_retention_database = True
            self.bus.publish("site", {})
            return values

    async def update(self, actor: str, fields: dict[str, Any]) -> None:
        """Apply ``fields``, any subset of `values()`; store and audit each key whose value
        differs from the one in force, and publish `site` when any did. An area before its
        switch is refused whole."""
        async with self.lock:
            if "site" in fields and not self.site_database:
                raise SiteSettingsError(409, SWITCH_FIRST)
            if fields.keys() & {"units", "retention"} and not self.units_retention_database:
                raise SiteSettingsError(409, UNITS_RETENTION_FIRST)
            new = self.values()
            changed: list[tuple[str, dict[str, Any]]] = []
            for group, values in fields.get("user_defaults", {}).items():
                for key, value in values.items():
                    if new["user_defaults"][group][key] != value:
                        new["user_defaults"][group][key] = value
                        changed.append((f"user_defaults.{group}.{key}", {"value": value}))
            for area in ("branding", "site", "units", "retention"):
                for key, value in fields.get(area, {}).items():
                    was = new[area][key]
                    if was != value:
                        new[area][key] = value
                        detail = {"value": value, **({"was": was} if area == "retention" else {})}
                        changed.append((f"{area}.{key}", detail))
            site = {k: new["site"][k] for k in ("name", "timezone")}
            location = {k: new["site"][k] for k in LOCATION_KEYS}
            if (location["latitude"] is None) != (location["longitude"] is None):
                raise SiteSettingsError(
                    422, "latitude and longitude are set together or not at all"
                )
            if not changed:
                return
            targets = {target for target, _ in changed}
            rows = {a: new[a] for a in sorted({t.split(".")[0] for t in targets} - {"site"})}
            if targets & {"site.name", "site.timezone"}:
                rows["site"] = site
            moved = bool(targets & {"site.latitude", "site.longitude"})
            unset = location["latitude"] is None
            if moved and not unset:
                rows[SITE_LOCATION_KEY] = location
            await self.storage.save_site_settings(
                rows,
                [(actor, "site_settings.update", t, d) for t, d in changed],
                remove=[SITE_LOCATION_KEY] if moved and unset else [],
            )
            self.user_defaults, self.branding = new["user_defaults"], new["branding"]
            self.site, self.location = site, location
            self.units, self.retention = new["units"], new["retention"]
            self.bus.publish("site", {})
        if targets & {"site.timezone", "site.latitude", "site.longitude"}:
            for listener in self.listeners:
                await listener()
