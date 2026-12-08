# SPDX-License-Identifier: Apache-2.0
"""Site settings (docs/specs/site-settings.md): the defaults each user's preferences start
from and how the installed app presents itself, which have no `config/sensable.yaml` key and take
the built-in values until stored; and the site's name and time zone (docs/specs/site-area.md)
and its temperature unit and retention (docs/specs/units-retention.md), which the file sets
until an admin moves each area into Sensable; and the app's own name (docs/specs/app-name.md), which
only the file sets and the database keeps.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import timedelta
from typing import Any

from .bus import Bus
from .config import SiteConfig, fmt_duration, parse_duration
from .push import DEFAULT_PREFS
from .storage.repo import SITE_SOURCE_KEY, UNITS_RETENTION_SOURCE_KEY, Storage

log = logging.getLogger(__name__)

# The preferences a site default exists for; mutes and units have none.
DEFAULT_KEYS = {
    "push": ("enabled", "min_severity", "resolved", "sticky_critical"),
    "display": ("theme", "clock", "range_hours"),
}
BRANDING = {"description": "Zigbee sensor monitoring and alerts", "theme_color": "#0f1416"}
DEFAULT_APP_NAME = "Sensable"


def built_in_defaults() -> dict[str, dict[str, Any]]:
    return {g: {k: DEFAULT_PREFS[g][k] for k in keys} for g, keys in DEFAULT_KEYS.items()}


SWITCH_FIRST = "the name and time zone are set in config/sensable.yaml; move them here first"
UNITS_RETENTION_FIRST = (
    "the temperature unit and retention are set in config/sensable.yaml; move them here first"
)


class SiteSettingsError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class SiteSettings:
    """The values in force. Every change takes ``lock``."""

    def __init__(self, storage: Storage, bus: Bus, cfg: SiteConfig) -> None:
        self.storage = storage
        self.bus = bus
        self.cfg = cfg
        self.app_name = DEFAULT_APP_NAME
        self.user_defaults = built_in_defaults()
        self.branding = dict(BRANDING)
        self.site = {"name": cfg.site.name, "timezone": cfg.site.timezone}
        self.site_database = False
        self.units = {"temperature": cfg.units.temperature}
        self.retention = {
            "raw_messages": fmt_duration(cfg.retention.raw_messages),
            "readings": fmt_duration(cfg.retention.readings),
        }
        self.units_retention_database = False
        self.lock = asyncio.Lock()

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
            self.site_database = True
            if "site" in self.cfg.model_fields_set:
                log.warning(
                    "ignoring site in config/sensable.yaml: the name and time zone are set in Sensable "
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
            "site": dict(self.site),
            "site_source": self.site_source,
            "units": dict(self.units),
            "retention": dict(self.retention),
            "units_retention_source": self.units_retention_source,
        }

    def plan_import(self) -> dict[str, str]:
        if self.site_database:
            raise SiteSettingsError(409, "the name and time zone are already managed here")
        return dict(self.site)

    async def import_(self, actor: str) -> dict[str, str]:
        async with self.lock:
            values = self.plan_import()
            await self.storage.save_site_settings(
                {"site": values}, [(actor, "site.import", None, values)], switch=SITE_SOURCE_KEY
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
            if not changed:
                return
            areas = {target.split(".")[0] for target, _ in changed}
            await self.storage.save_site_settings(
                {a: new[a] for a in sorted(areas)},
                [(actor, "site_settings.update", t, d) for t, d in changed],
            )
            self.user_defaults, self.branding = new["user_defaults"], new["branding"]
            self.site, self.units, self.retention = new["site"], new["units"], new["retention"]
            self.bus.publish("site", {})
