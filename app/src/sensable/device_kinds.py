# SPDX-License-Identifier: Apache-2.0
"""Device kinds an admin makes in Sensable, such as Light (docs/specs/designation-kinds.md).

A kind is a name with an id derived from it; a designation of a kinded type names one in
``device_kind``. ``DeviceKinds`` answers the kinds and is the admin's write path for them: every
change holds the lock device settings writes hold, is committed, and only then replaces what it
answers.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from .device_settings import DeviceSettingsError, settings_row
from .layout import new_id
from .text import clean_text, trim

if TYPE_CHECKING:
    from .bus import Bus
    from .device_settings import DeviceSettings
    from .registry import Device, Registry
    from .storage.repo import Storage

MAX_NAME = 40
MAX_KINDS = 100
CONFIG_MODE = "device kinds are managed in Sensable once device settings are"


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    used_by: int


def kind_of(designation: Any) -> str | None:
    """The device kind a stored designation names: its model's, or the stored JSON's when its
    type is not installed."""
    if isinstance(designation, BaseModel):
        return getattr(designation, "device_kind", None)
    if isinstance(designation, dict):
        return designation.get("device_kind")
    return None


class DeviceKinds:
    """The kinds, and the admin's write path for them. ``lock`` is the one
    ``DeviceSettingsAdmin`` writes hold too, so a kind cannot be removed while a designation of it
    is saved."""

    def __init__(
        self, storage: Storage, settings: DeviceSettings, registry: Registry, bus: Bus
    ) -> None:
        self.storage = storage
        self.settings = settings
        self.registry = registry
        self.bus = bus
        self.lock = asyncio.Lock()
        self.names: dict[str, str] = {}

    async def start(self) -> None:
        self.names = {r["id"]: r["name"] for r in await self.storage.load_device_kinds()}

    # ------------------------------------------------------------ reads
    def _carrying(self, kind_id: str) -> list[tuple[str, Device | None]]:
        """Each device whose settings hold a designation of the kind, as (id, device or None)."""
        return [
            (dev_id, self.registry.by_id.get(dev_id))
            for dev_id, e in self.settings.rows.items()
            if kind_of(e.designation) == kind_id
        ]

    def users(self, kind_id: str) -> list[Device]:
        """The devices in their transports' device lists carrying a designation of the kind."""
        return [d for _, d in self._carrying(kind_id) if d is not None and d.in_catalog]

    def all(self) -> list[Kind]:
        """Every kind, sorted by name ignoring case."""
        kinds = [Kind(k, n, len(self.users(k))) for k, n in self.names.items()]
        return sorted(kinds, key=lambda k: (k.name.casefold(), k.id))

    def get(self, kind_id: str) -> Kind:
        if kind_id not in self.names:
            raise DeviceSettingsError(404, "no such kind")
        return Kind(kind_id, self.names[kind_id], len(self.users(kind_id)))

    # ------------------------------------------------------------ checks
    def _need_database(self) -> None:
        if not self.settings.database:
            raise DeviceSettingsError(409, CONFIG_MODE)

    def _name(self, raw: str, kind_id: str | None) -> str:
        """The trimmed name, unless it is too short or long, holds control characters, or is
        another kind's name ignoring case."""
        name = trim(raw)
        if not 1 <= len(name) <= MAX_NAME:
            raise DeviceSettingsError(422, f"name: must be 1 to {MAX_NAME} characters")
        try:
            clean_text(name, "name")
        except ValueError as exc:
            raise DeviceSettingsError(422, str(exc)) from None
        for other, existing in self.names.items():
            if other != kind_id and existing.casefold() == name.casefold():
                raise DeviceSettingsError(409, f"a kind named {existing} exists")
        return name

    # ------------------------------------------------------------ writes
    async def add(self, actor: str, raw: str) -> Kind:
        async with self.lock:
            self._need_database()
            name = self._name(raw, None)
            if len(self.names) >= MAX_KINDS:
                raise DeviceSettingsError(409, f"at most {MAX_KINDS} kinds")
            kind_id = new_id(name, set(self.names), fallback="kind")
            await self.storage.add_device_kind(
                {"id": kind_id, "name": name},
                (actor, "device_kind.add", kind_id, {"name": name}),
            )
            self.names[kind_id] = name
            self.bus.publish("site", {})
            return Kind(kind_id, name, 0)

    async def rename(self, actor: str, kind_id: str, raw: str) -> Kind:
        async with self.lock:
            self._need_database()
            old = self.get(kind_id).name
            name = self._name(raw, kind_id)
            await self.storage.rename_device_kind(
                kind_id, name, (actor, "device_kind.rename", kind_id, {"name": name, "from": old})
            )
            self.names[kind_id] = name
            self.bus.publish("site", {})
            return self.get(kind_id)

    async def remove(self, actor: str, kind_id: str) -> None:
        """Refused while a listed device carries a designation of the kind; one on a device no
        longer listed, which cannot be edited, is removed with it."""
        async with self.lock:
            self._need_database()
            name = self.get(kind_id).name
            users = self.users(kind_id)
            if users:
                labels = sorted((self.settings.label(d) for d in users), key=str.casefold)
                raise DeviceSettingsError(
                    409,
                    f"{name} is the kind of {', '.join(labels)}: remove their designation first",
                )
            rows = self.settings.rows
            left = {
                dev_id: replace(rows[dev_id], designation=None)
                for dev_id, _ in self._carrying(kind_id)
            }
            await self.storage.remove_device_kind(
                kind_id,
                [settings_row(d, e) for d, e in left.items()],
                (
                    actor,
                    "device_kind.remove",
                    kind_id,
                    {"name": name, "designations_removed": len(left)},
                ),
            )
            self.settings.load({**rows, **left})
            del self.names[kind_id]
            self.bus.publish("site", {})
