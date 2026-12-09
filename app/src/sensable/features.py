# SPDX-License-Identifier: Apache-2.0
"""The `features` area: device control, pairing, metrics and firmware updates
(docs/specs/features-switch.md, docs/specs/firmware-updates.md).

``config/sensable.yaml`` sets control, pairing and firmware, and ``Settings.metrics_enabled`` sets metrics,
until an admin moves the area into Sensable's database with a one-way switch.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from .bus import Bus
from .config import Settings, SiteConfig
from .storage.repo import Storage

log = logging.getLogger(__name__)

KEYS = ("control", "pairing", "metrics", "firmware")
# A key added after a stored value or import audit entry was written reads as off.
ADDED = ("firmware",)
SWITCH_FIRST = "features come from config/sensable.yaml and .env; switch with POST /api/v1/features/import first"


class FeaturesError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


class Features:
    """The values in force. The switch and every change take ``lock``."""

    def __init__(self, cfg: SiteConfig, settings: Settings, storage: Storage, bus: Bus) -> None:
        self.cfg = cfg
        self.settings = settings
        self.storage = storage
        self.bus = bus
        # Called after each change in Sensable with the values in force and the keys it changed.
        self.listeners: list[Callable[[dict[str, bool], dict[str, bool]], Awaitable[None]]] = []
        self.database = False
        self._values = {
            "control": cfg.features.control,
            "pairing": cfg.features.pairing,
            "metrics": settings.metrics_enabled,
            "firmware": cfg.features.firmware,
        }
        self.lock = asyncio.Lock()

    @property
    def source(self) -> str:
        return "database" if self.database else "config"

    @property
    def control(self) -> bool:
        return self._values["control"]

    @property
    def pairing(self) -> bool:
        return self._values["pairing"]

    @property
    def metrics(self) -> bool:
        return self._values["metrics"]

    @property
    def firmware(self) -> bool:
        return self._values["firmware"]

    @property
    def values(self) -> dict[str, bool]:
        return dict(self._values)

    async def start(self) -> None:
        stored = await self.storage.load_features()
        if stored is None:
            return
        self.database = True
        self._values = {
            k: bool(stored[k] if k not in ADDED else stored.get(k, False)) for k in KEYS
        }
        ignored = []
        if "features" in self.cfg.model_fields_set:
            ignored.append("the features section of config/sensable.yaml")
        if "metrics_enabled" in self.settings.model_fields_set:
            ignored.append("SENSABLE_METRICS_ENABLED")
        if ignored:
            log.warning(
                "ignoring %s: control, pairing, metrics and firmware are set in Sensable "
                "(docs/specs/features-switch.md)",
                " and ".join(ignored),
            )

    def plan_import(self) -> dict[str, bool]:
        if self.database:
            raise FeaturesError(409, "features are already managed here")
        return self.values

    async def import_(self, actor: str) -> dict[str, bool]:
        async with self.lock:
            values = self.plan_import()
            await self.storage.save_features(
                values, [(actor, "features.import", None, values)], switch=True
            )
            self.database = True
            self.bus.publish("site", {})
            return values

    async def update(self, actor: str, fields: dict[str, bool]) -> None:
        async with self.lock:
            if not self.database:
                raise FeaturesError(409, SWITCH_FIRST)
            changed = {k: v for k, v in fields.items() if self._values[k] != v}
            if not changed:
                return
            values = {**self._values, **changed}
            await self.storage.save_features(
                values, [(actor, "features.update", k, {"value": v}) for k, v in changed.items()]
            )
            self._values = values
            self.bus.publish("site", {})
        for listener in self.listeners:
            await listener(values, changed)

    async def changed(self) -> dict[str, dict[str, Any] | None]:
        """Per key, the latest audit row that set it; all None before the switch."""
        out: dict[str, dict[str, Any] | None] = dict.fromkeys(KEYS)
        if not self.database:
            return out
        for row in await self.storage.features_audit():
            detail = row["detail"]
            if row["action"] == "features.import":
                got = {k: detail[k] if k not in ADDED else detail.get(k, False) for k in KEYS}
            else:
                got = {row["target"]: detail["value"]}
            for k, v in got.items():
                if out[k] is None:
                    out[k] = {"by": row["actor"], "at": row["ts"], "value": v}
            if all(out.values()):
                break
        return out
