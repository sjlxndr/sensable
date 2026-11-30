# SPDX-License-Identifier: Apache-2.0
"""In-memory view of devices: Z2M catalog + config overrides + live state."""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime
from typing import TYPE_CHECKING, Any

from .catalog import DeviceInfo, PropertySpec, infer_spec, placeholder_id
from .config import DeviceOverride, SiteConfig
from .derived import with_derived

if TYPE_CHECKING:
    from .device_settings import DeviceSettings

NUMERIC = ("numeric",)


class Device:
    def __init__(self, id: str, friendly_name: str) -> None:
        self.id = id
        self.friendly_name = friendly_name
        self.info: DeviceInfo | None = None
        self.properties: dict[str, PropertySpec] = {}
        self.state: dict[str, Any] = {}
        self.last_seen: datetime | None = None
        self.availability: str | None = None
        self.availability_at: datetime | None = None
        self.in_catalog = False

    def override(self, cfg: SiteConfig) -> DeviceOverride:
        return cfg.devices.get(self.friendly_name) or cfg.devices.get(self.id) or DeviceOverride()

    @property
    def removed(self) -> bool:
        """Was in Zigbee2MQTT's device list but isn't any more (removed, or simulator leftovers)."""
        return not self.in_catalog and not self.id.startswith("unknown-")

    @property
    def battery_powered(self) -> bool:
        return bool(self.info and self.info.battery_powered) or "battery" in self.properties

    def spec(self, prop: str, value: Any) -> PropertySpec | None:
        spec = self.properties.get(prop)
        if spec is None:
            spec = infer_spec(prop, value)
            if spec is not None:
                self.properties[prop] = spec  # remember inferred numeric keys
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
        self.bridge: dict[str, Any] = {"state": None, "info": None}
        self.lock = asyncio.Lock()

    def get(self, key: str) -> Device | None:
        return self.by_id.get(key) or self.by_name.get(key)

    def _index(self, dev: Device) -> None:
        self.by_id[dev.id] = dev
        self.by_name[dev.friendly_name] = dev

    def load_rows(self, rows: list[dict[str, Any]]) -> None:
        from .catalog import PropertySpec

        for r in rows:
            dev = Device(r["id"], r["friendly_name"])
            stored = {
                k: PropertySpec(
                    **{f: v for f, v in p.items() if f not in {"writable", "diagnostic"}}
                )
                for k, p in (r.get("properties") or {}).items()
            }
            dev.properties = with_derived(stored)
            dev.info = (
                DeviceInfo(
                    ieee_address=r["id"],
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

    def apply_catalog(self, infos: list[DeviceInfo]) -> list[dict[str, Any]]:
        """Update from bridge/devices; returns rows for storage."""
        rows = []
        seen = set()
        for info in infos:
            if info.type == "Coordinator":
                continue
            seen.add(info.ieee_address)
            dev = self.by_id.get(info.ieee_address)
            placeholder = self.by_id.pop(placeholder_id(info.friendly_name), None)
            if dev is None:
                dev = Device(info.ieee_address, info.friendly_name)
                if placeholder:
                    dev.state, dev.last_seen = placeholder.state, placeholder.last_seen
            old_name = dev.friendly_name
            if self.by_name.get(old_name) is dev:
                del self.by_name[old_name]
            dev.friendly_name = info.friendly_name
            dev.info = info
            dev.properties = with_derived(dict(info.properties))
            dev.in_catalog = True
            self._index(dev)
            rows.append(
                {
                    "id": dev.id,
                    "friendly_name": dev.friendly_name,
                    "type": info.type,
                    "model": info.model,
                    "vendor": info.vendor,
                    "description": info.description,
                    "power_source": info.power_source,
                    "properties": {k: _spec_row(v) for k, v in info.properties.items()},
                }
            )
        for dev in self.by_id.values():
            if dev.in_catalog and dev.id not in seen:
                dev.in_catalog = False
        return rows

    def resolve_topic_name(self, name: str) -> Device:
        dev = self.by_name.get(name)
        if dev is None:
            dev = Device(placeholder_id(name), name)
            self._index(dev)
        return dev

    def visible(self) -> list[Device]:
        out = [d for d in self.by_id.values() if not self.settings.hidden(d) and not d.removed]
        return sorted(out, key=lambda d: (d.override(self.cfg).label or d.friendly_name).lower())


def _spec_row(s: PropertySpec) -> dict[str, Any]:
    # `derived` stays out of the stored row, so an image without the field can still load it.
    return {k: v for k, v in asdict(s).items() if v is not None and k != "derived"}
