# SPDX-License-Identifier: Apache-2.0
"""Site settings with no `config/zbui.yaml` key (docs/specs/site-settings.md): the defaults
each user's preferences start from, and how the installed app presents itself. With nothing
stored, the built-in values apply.
"""

from __future__ import annotations

import asyncio
from typing import Any

from .bus import Bus
from .push import DEFAULT_PREFS
from .storage.repo import Storage

# The preferences a site default exists for; mutes and units have none.
DEFAULT_KEYS = {
    "push": ("enabled", "min_severity", "resolved", "sticky_critical"),
    "display": ("theme", "clock", "range_hours"),
}
BRANDING = {"description": "Zigbee sensor monitoring and alerts", "theme_color": "#0f1416"}


def built_in_defaults() -> dict[str, dict[str, Any]]:
    return {g: {k: DEFAULT_PREFS[g][k] for k in keys} for g, keys in DEFAULT_KEYS.items()}


class SiteSettings:
    """The values in force. Every change takes ``lock``."""

    def __init__(self, storage: Storage, bus: Bus) -> None:
        self.storage = storage
        self.bus = bus
        self.user_defaults = built_in_defaults()
        self.branding = dict(BRANDING)
        self.lock = asyncio.Lock()

    async def start(self) -> None:
        stored = await self.storage.load_site_settings()
        if (d := stored.get("user_defaults")) is not None:
            self.user_defaults = {g: {**v, **d.get(g, {})} for g, v in built_in_defaults().items()}
        if (b := stored.get("branding")) is not None:
            self.branding = {**BRANDING, **b}

    def values(self) -> dict[str, Any]:
        return {
            "user_defaults": {g: dict(v) for g, v in self.user_defaults.items()},
            "branding": dict(self.branding),
        }

    async def update(self, actor: str, fields: dict[str, Any]) -> None:
        """Apply ``fields``, any subset of `values()`; store and audit each key whose value
        differs from the one in force, and publish `site` when any did."""
        async with self.lock:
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
            if not changed:
                return
            areas = {target.split(".")[0] for target, _ in changed}
            await self.storage.save_site_settings(
                {a: new[a] for a in sorted(areas)},
                [(actor, "site_settings.update", t, {"value": v}) for t, v in changed],
            )
            self.user_defaults, self.branding = new["user_defaults"], new["branding"]
            self.bus.publish("site", {})
