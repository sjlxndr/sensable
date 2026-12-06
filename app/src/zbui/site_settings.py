# SPDX-License-Identifier: Apache-2.0
"""Site settings (docs/specs/site-settings.md): the defaults each user's preferences start
from and how the installed app presents itself, which have no `config/zbui.yaml` key and take
the built-in values until stored; and the site's name and time zone, which the file sets until
an admin moves them into zbui (docs/specs/site-area.md).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .bus import Bus
from .config import SiteConfig
from .push import DEFAULT_PREFS
from .storage.repo import SITE_SOURCE_KEY, Storage

log = logging.getLogger(__name__)

# The preferences a site default exists for; mutes and units have none.
DEFAULT_KEYS = {
    "push": ("enabled", "min_severity", "resolved", "sticky_critical"),
    "display": ("theme", "clock", "range_hours"),
}
BRANDING = {"description": "Zigbee sensor monitoring and alerts", "theme_color": "#0f1416"}


def built_in_defaults() -> dict[str, dict[str, Any]]:
    return {g: {k: DEFAULT_PREFS[g][k] for k in keys} for g, keys in DEFAULT_KEYS.items()}


SWITCH_FIRST = "the name and time zone are set in config/zbui.yaml; move them into zbui first"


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
        self.user_defaults = built_in_defaults()
        self.branding = dict(BRANDING)
        self.site = {"name": cfg.site.name, "timezone": cfg.site.timezone}
        self.site_database = False
        self.lock = asyncio.Lock()

    @property
    def site_source(self) -> str:
        return "database" if self.site_database else "config"

    async def start(self) -> None:
        stored = await self.storage.load_site_settings()
        if (d := stored.get("user_defaults")) is not None:
            self.user_defaults = {g: {**v, **d.get(g, {})} for g, v in built_in_defaults().items()}
        if (b := stored.get("branding")) is not None:
            self.branding = {**BRANDING, **b}
        if stored.get(SITE_SOURCE_KEY) == "database":
            self.site = dict(stored["site"])
            self.site_database = True
            if "site" in self.cfg.model_fields_set:
                log.warning(
                    "ignoring site in config/zbui.yaml: the name and time zone are set in zbui "
                    "(docs/specs/site-area.md)"
                )

    def values(self) -> dict[str, Any]:
        return {
            "user_defaults": {g: dict(v) for g, v in self.user_defaults.items()},
            "branding": dict(self.branding),
            "site": dict(self.site),
            "site_source": self.site_source,
        }

    def plan_import(self) -> dict[str, str]:
        if self.site_database:
            raise SiteSettingsError(409, "the name and time zone are already managed in zbui")
        return dict(self.site)

    async def import_(self, actor: str) -> dict[str, str]:
        async with self.lock:
            values = self.plan_import()
            await self.storage.save_site_settings(
                {"site": values}, [(actor, "site.import", None, values)], switch=True
            )
            self.site_database = True
            self.bus.publish("site", {})
            return values

    async def update(self, actor: str, fields: dict[str, Any]) -> None:
        """Apply ``fields``, any subset of `values()`; store and audit each key whose value
        differs from the one in force, and publish `site` when any did. ``site`` before the
        switch is refused whole."""
        async with self.lock:
            if "site" in fields and not self.site_database:
                raise SiteSettingsError(409, SWITCH_FIRST)
            new = self.values()
            changed: list[tuple[str, Any]] = []
            for group, values in fields.get("user_defaults", {}).items():
                for key, value in values.items():
                    if new["user_defaults"][group][key] != value:
                        new["user_defaults"][group][key] = value
                        changed.append((f"user_defaults.{group}.{key}", value))
            for key, value in fields.get("branding", {}).items():
                if new["branding"][key] != value:
                    new["branding"][key] = value
                    changed.append((f"branding.{key}", value))
            for key, value in fields.get("site", {}).items():
                if new["site"][key] != value:
                    new["site"][key] = value
                    changed.append((f"site.{key}", value))
            if not changed:
                return
            areas = {target.split(".")[0] for target, _ in changed}
            await self.storage.save_site_settings(
                {a: new[a] for a in sorted(areas)},
                [(actor, "site_settings.update", t, {"value": v}) for t, v in changed],
            )
            self.user_defaults, self.branding = new["user_defaults"], new["branding"]
            self.site = new["site"]
            self.bus.publish("site", {})
