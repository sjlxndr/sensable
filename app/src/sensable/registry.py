# SPDX-License-Identifier: Apache-2.0
"""In-memory view of devices: what their transports describe, config overrides and live state."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .config import DeviceOverride, SiteConfig
from .derived import with_derived
from .properties import (
    DERIVED,
    INFERENCE,
    SELF_DESCRIPTION,
    DeviceInfo,
    PropertySpec,
    apply_override,
    infer_spec,
)

if TYPE_CHECKING:
    from .device_settings import DeviceSettings

NUMERIC = ("numeric",)


class Device:
    def __init__(
        self, id: str, friendly_name: str, transport: str = "", provisional: bool = False
    ) -> None:
        self.id = id
        self.friendly_name = friendly_name
        self.transport = transport
        """The transport that last sent an event for the device."""
        self.provisional = provisional
        """The ID stands for a device its transport has not listed yet."""
        self.info: DeviceInfo | None = None
        self.below: dict[str, PropertySpec] = {}
        """Each property's spec from the layers below any override, derived ones included."""
        self.sources: dict[str, str] = {}
        """Each property's layer below any override: self-description, inference or derived."""
        self.overrides: dict[str, dict[str, Any]] = {}
        """An admin's override fields by property, shared with the registry."""
        self.properties: dict[str, PropertySpec] = {}
        """The resolved specs: ``below`` with the overrides merged in."""
        self.state: dict[str, Any] = {}
        self.last_seen: datetime | None = None
        self.availability: str | None = None
        self.availability_at: datetime | None = None
        self.in_catalog = False
        self.name_shared = False
        """Another device has the same friendly name, so the name refers to neither."""

    def config_key(self, keys: Collection[str]) -> str | None:
        """The key among ``keys`` that names this device: its ID, else its friendly name unless
        another device shares it; None when neither is a key (docs/specs/transports.md, Phase 1)."""
        if self.id in keys:
            return self.id
        if not self.name_shared and self.friendly_name in keys:
            return self.friendly_name
        return None

    def override(self, cfg: SiteConfig) -> DeviceOverride:
        key = self.config_key(cfg.devices)
        return cfg.devices[key] if key is not None else DeviceOverride()

    @property
    def removed(self) -> bool:
        """Not listed by its transport, and not waiting to be (removed, or simulator leftovers)."""
        return not self.in_catalog and not self.provisional

    @property
    def battery_powered(self) -> bool:
        return bool(self.info and self.info.battery_powered) or "battery" in self.properties

    def describe(self, specs: dict[str, PropertySpec]) -> None:
        """The transport's description: it replaces the described specs, and the inferred specs of
        properties it does not describe stay."""
        inferred = {
            k: s
            for k, s in self.below.items()
            if self.sources.get(k) == INFERENCE and k not in specs
        }
        self.sources = {k: SELF_DESCRIPTION for k in specs} | {k: INFERENCE for k in inferred}
        self._resolve({**specs, **inferred})

    def resolve(self) -> None:
        """Merge the overrides again, after one changed."""
        self._resolve({k: s for k, s in self.below.items() if not s.derived})

    def _resolve(self, base: dict[str, PropertySpec]) -> None:
        self.below = with_derived(base)
        for k, s in self.below.items():
            if s.derived:
                self.sources[k] = DERIVED
        self.properties = {
            k: apply_override(s, self.overrides[k]) if k in self.overrides and not s.derived else s
            for k, s in self.below.items()
        }

    def spec(self, prop: str, value: Any) -> PropertySpec | None:
        spec = self.properties.get(prop)
        if spec is None:
            inferred = infer_spec(prop, value)
            if inferred is not None:  # remember inferred numeric keys
                self.sources[prop] = INFERENCE
                self._resolve(
                    {**{k: s for k, s in self.below.items() if not s.derived}, prop: inferred}
                )
                spec = self.properties[prop]
        return spec


def check_property(dev: Device, prop: str, types: tuple[str, ...], field: str) -> None:
    """``ValueError`` at ``field`` unless the device reports ``prop`` as one of ``types``."""
    spec = dev.properties.get(prop)
    if spec is None or spec.type not in types:
        kinds = " or ".join(types)
        raise ValueError(f"{field}: {prop!r} is not a {kinds} property of the device")


class Registry:
    def __init__(self, cfg: SiteConfig, settings: DeviceSettings) -> None:
        self.cfg = cfg
        self.settings = settings
        self.by_id: dict[str, Device] = {}
        self.by_name: dict[str, Device] = {}
        self.overrides: dict[str, dict[str, dict[str, Any]]] = {}
        """Admin overrides by device ID, then property; each device holds its own entry."""
        self.lock = asyncio.Lock()

    def get(self, key: str) -> Device | None:
        """The device with this ID, else the one device with this friendly name."""
        dev = self.by_id.get(key)
        if dev is None:
            dev = self.by_name.get(key)
            if dev is not None and dev.name_shared:
                return None
        return dev

    def _index(self, dev: Device) -> None:
        self.by_id[dev.id] = dev
        self.by_name[dev.friendly_name] = dev
        dev.overrides = self.overrides.setdefault(dev.id, {})
        dev.resolve()

    def load_overrides(self, rows: dict[str, dict[str, dict[str, Any]]]) -> None:
        """The stored overrides, by device ID then property; before the devices load."""
        self.overrides = rows

    def _mark_shared_names(self) -> None:
        counts = Counter(d.friendly_name for d in self.by_id.values())
        for d in self.by_id.values():
            d.name_shared = counts[d.friendly_name] > 1

    def add(self, dev: Device) -> None:
        self._index(dev)
        self._mark_shared_names()

    def load_rows(
        self,
        rows: list[dict[str, Any]],
        provisional: Callable[[str, str], bool] = lambda device_id, transport: False,
    ) -> None:
        """``provisional(id, transport)``: whether the ID is one its transport has not listed."""
        # Listed devices are indexed last, so a name they share with a removed one is theirs.
        for r in sorted(rows, key=lambda r: bool(r.get("in_catalog"))):
            dev = Device(
                r["id"],
                r["friendly_name"],
                r["transport"],
                provisional(r["id"], r["transport"]),
            )
            stored = {
                k: PropertySpec(
                    **{f: v for f, v in p.items() if f not in {"writable", "diagnostic"}}
                )
                for k, p in (r.get("properties") or {}).items()
            }
            dev.describe(stored)
            dev.info = (
                DeviceInfo(
                    id=r["id"],
                    friendly_name=r["friendly_name"],
                    type=r.get("type"),
                    model=r.get("model"),
                    vendor=r.get("vendor"),
                    description=r.get("description"),
                    power_source=r.get("power_source"),
                    properties=stored,
                )
                if r.get("in_catalog")
                else None
            )
            dev.state = r.get("last_state") or {}
            dev.last_seen = r.get("last_seen")
            dev.availability = r.get("availability")
            dev.availability_at = r.get("availability_at")
            dev.in_catalog = bool(r.get("in_catalog"))
            self._index(dev)
        self._mark_shared_names()

    def apply_seen(
        self, transport: str, info: DeviceInfo, replaces: str | None, listed: bool
    ) -> dict[str, Any]:
        """A device its transport described: the device, made or updated, taking over the
        provisional device ``replaces`` names. Returns its row for storage."""
        dev = self.by_id.get(info.id)
        replaced = self.by_id.pop(replaces, None) if replaces else None
        if replaced is not None and self.by_name.get(replaced.friendly_name) is replaced:
            del self.by_name[replaced.friendly_name]
        if dev is None:
            dev = Device(info.id, info.friendly_name)
            if replaced is not None:
                dev.state, dev.last_seen = replaced.state, replaced.last_seen
        old_name = dev.friendly_name
        if self.by_name.get(old_name) is dev:
            del self.by_name[old_name]
        dev.friendly_name = info.friendly_name
        dev.transport = transport
        dev.provisional = not listed
        dev.info = info
        dev.describe(dict(info.properties))
        dev.in_catalog = listed
        self.add(dev)
        return {
            "id": dev.id,
            "transport": transport,
            "friendly_name": dev.friendly_name,
            "type": info.type,
            "model": info.model,
            "vendor": info.vendor,
            "description": info.description,
            "power_source": info.power_source,
            "properties": {k: _spec_row(v) for k, v in info.properties.items()},
            "in_catalog": listed,
        }

    def apply_list(self, transport: str, ids: Collection[str]) -> None:
        """The transport's complete list: its own devices missing from it are unlisted."""
        for dev in self.by_id.values():
            if dev.transport == transport and dev.in_catalog and dev.id not in ids:
                dev.in_catalog = False

    def visible(self) -> list[Device]:
        out = [d for d in self.by_id.values() if not self.settings.hidden(d) and not d.removed]
        return sorted(out, key=lambda d: self.settings.label(d).lower())


def _spec_row(s: PropertySpec) -> dict[str, Any]:
    # `derived` stays out of the stored row, so an image without the field can still load it.
    return {k: v for k, v in asdict(s).items() if v is not None and k != "derived"}
