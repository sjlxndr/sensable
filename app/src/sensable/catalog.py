# SPDX-License-Identifier: Apache-2.0
"""Device catalog built from Zigbee2MQTT's retained ``<base>/bridge/devices`` message.

Zigbee2MQTT describes every property a device publishes in its ``exposes`` list
(https://www.zigbee2mqtt.io/guide/usage/exposes.html). We flatten that into a
``PropertySpec`` per payload key, which is what lets new device types work with
no code changes.
"""

from __future__ import annotations

import builtins
import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Any

# Exposes "access" bitmask: 1 = published in state, 2 = settable via /set, 4 = gettable via /get.
ACCESS_STATE = 1
ACCESS_SET = 2
ACCESS_GET = 4

# Properties that describe the link/device rather than the environment.
DIAGNOSTIC = {"linkquality", "battery", "battery_low", "update", "update_available"}


@dataclass(slots=True)
class PropertySpec:
    property: str
    type: str  # numeric | binary | enum | text | list | composite | unknown
    name: str
    label: str | None = None
    unit: str | None = None
    access: int = ACCESS_STATE
    value_min: float | None = None
    value_max: float | None = None
    value_step: float | None = None
    value_on: Any = None
    value_off: Any = None
    values: list[Any] | None = None
    description: str | None = None
    category: str | None = None  # Z2M "config" / "diagnostic" or None
    group: str | None = None  # parent composite/specific type, e.g. "switch"
    derived: bool = False  # computed by Sensable, not reported (sensable.derived); never stored

    @builtins.property
    def writable(self) -> bool:
        return bool(self.access & ACCESS_SET)

    @builtins.property
    def diagnostic(self) -> bool:
        # Battery voltage (mV) is diagnostic; mains voltage (V) on a plug is a measurement.
        return (
            self.category == "diagnostic"
            or self.property in DIAGNOSTIC
            or (self.property == "voltage" and self.unit == "mV")
        )

    def to_value(self, raw: Any) -> float | None:
        """Convert a payload value into a float for time-series storage, if meaningful."""
        if self.type == "binary":
            if raw == self.value_on:
                return 1.0
            if raw == self.value_off:
                return 0.0
            return None
        if isinstance(raw, bool):
            return 1.0 if raw else 0.0
        if isinstance(raw, int | float):
            return float(raw)
        return None

    def as_dict(self) -> dict[str, Any]:
        d = {k: getattr(self, k) for k in self.__slots__}
        d["writable"] = self.writable
        d["diagnostic"] = self.diagnostic
        return {k: v for k, v in d.items() if v is not None}


@dataclass(slots=True)
class DeviceInfo:
    ieee_address: str
    friendly_name: str
    type: str | None = None  # Coordinator | Router | EndDevice
    model: str | None = None
    vendor: str | None = None
    description: str | None = None
    power_source: str | None = None
    supported: bool = True
    interview_completed: bool = True
    disabled: bool = False
    properties: dict[str, PropertySpec] = field(default_factory=dict)

    @builtins.property
    def battery_powered(self) -> bool:
        return (self.power_source or "").lower() == "battery" or "battery" in self.properties


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) else None


def flatten_exposes(exposes: list[dict[str, Any]], group: str | None = None) -> list[PropertySpec]:
    out: list[PropertySpec] = []
    for e in exposes or []:
        etype = e.get("type", "unknown")
        features = e.get("features")
        prop = e.get("property")
        # Specific types (switch, light, climate, lock, fan, cover) and composites carry features.
        # A composite with its own "property" nests values under that key (e.g. color: {x, y});
        # we keep it as one opaque property rather than guessing.
        if features and (etype != "composite" or not prop):
            out.extend(flatten_exposes(features, group=etype if etype != "composite" else group))
            continue
        if not prop:
            continue
        out.append(
            PropertySpec(
                property=prop,
                type=etype
                if etype in {"numeric", "binary", "enum", "text", "list"}
                else ("composite" if features else "unknown"),
                name=e.get("name", prop),
                label=e.get("label"),
                unit=e.get("unit"),
                access=int(e.get("access", ACCESS_STATE)),
                value_min=_num(e.get("value_min")),
                value_max=_num(e.get("value_max")),
                value_step=_num(e.get("value_step")),
                value_on=e.get("value_on"),
                value_off=e.get("value_off"),
                values=e.get("values"),
                description=e.get("description"),
                category=e.get("category"),
                group=group,
            )
        )
    return out


log = logging.getLogger(__name__)

# Zigbee2MQTT's own address form, and the friendly name's column size in storage.
_IEEE = re.compile(r"0x[0-9a-f]{16}")


def parse_bridge_devices(payload: list[dict[str, Any]]) -> list[DeviceInfo]:
    devices: list[DeviceInfo] = []
    for d in payload:
        ieee = d.get("ieee_address")
        name = d.get("friendly_name")
        if not isinstance(ieee, str) or not _IEEE.fullmatch(ieee):
            log.warning("bridge/devices entry refused: bad ieee_address %r", ieee)
            continue
        if not isinstance(name, str) or not 1 <= len(name) <= 255:
            log.warning("bridge/devices entry %s refused: bad friendly_name", ieee)
            continue
        definition = d.get("definition") or {}
        specs = flatten_exposes(definition.get("exposes") or [])
        props = {s.property: s for s in specs}
        # Z2M always adds linkquality to state payloads; newer definitions may omit it from exposes.
        if d.get("type") != "Coordinator" and "linkquality" not in props:
            props["linkquality"] = PropertySpec(
                property="linkquality",
                type="numeric",
                name="linkquality",
                unit="lqi",
                value_min=0,
                value_max=255,
                category="diagnostic",
            )
        devices.append(
            DeviceInfo(
                ieee_address=ieee,
                friendly_name=name,
                type=d.get("type"),
                model=definition.get("model") or d.get("model_id"),
                vendor=definition.get("vendor") or d.get("manufacturer"),
                description=definition.get("description"),
                power_source=d.get("power_source"),
                supported=bool(d.get("supported", True)),
                interview_completed=bool(d.get("interview_completed", True)),
                disabled=bool(d.get("disabled", False)),
                properties=props,
            )
        )
    return devices


ZIGBEE = "zigbee:"
"""The namespace of every device Zigbee2MQTT reports (docs/specs/transports.md)."""
ZIGBEE2MQTT = "zigbee2mqtt"
"""The transport that owns every device, until other transports exist."""


def zigbee_id(ieee: str) -> str:
    """The device ID of the device with this IEEE address."""
    return ZIGBEE + ieee


def ieee_of(device_id: str) -> str:
    """The address Zigbee2MQTT knows a device by, given its ID."""
    return device_id.removeprefix(ZIGBEE)


def placeholder_id(friendly_name: str) -> str:
    """Stable id for a device seen on MQTT before it appears in bridge/devices."""
    return zigbee_id("unknown-" + hashlib.sha256(friendly_name.encode()).hexdigest()[:16])


def is_placeholder(device_id: str) -> bool:
    return device_id.startswith(ZIGBEE + "unknown-")


def infer_spec(prop: str, value: Any) -> PropertySpec | None:
    """For payload keys not described by exposes: store plain numbers, show everything else raw."""
    if isinstance(value, bool):
        return PropertySpec(property=prop, type="binary", name=prop, value_on=True, value_off=False)
    if isinstance(value, int | float):
        return PropertySpec(property=prop, type="numeric", name=prop)
    return None
