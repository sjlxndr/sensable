# SPDX-License-Identifier: Apache-2.0
"""Device catalog built from Zigbee2MQTT's retained ``<base>/bridge/devices`` message.

Zigbee2MQTT describes every property a device publishes in its ``exposes`` list
(https://www.zigbee2mqtt.io/guide/usage/exposes.html). We flatten that into a
``PropertySpec`` per payload key, which is what lets new device types work with
no code changes.
"""

from __future__ import annotations

import hashlib
import logging
import re
from typing import Any

from ...properties import REPORTED, DeviceInfo, PropertySpec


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
                access=int(e.get("access", REPORTED)),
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


def _text(d: dict[str, Any], key: str) -> str | None:
    v = d.get(key)
    if v is not None and not isinstance(v, str):
        raise ValueError(f"{key} is not a string")
    return v


def parse_bridge_devices(payload: list[Any]) -> list[DeviceInfo]:
    """Each well-formed entry; a malformed one is refused and logged, and the others are read."""
    devices: list[DeviceInfo] = []
    for d in payload:
        if not isinstance(d, dict):
            log.warning("bridge/devices entry refused: not an object")
            continue
        ieee = d.get("ieee_address")
        name = d.get("friendly_name")
        if not isinstance(ieee, str) or not _IEEE.fullmatch(ieee):
            log.warning("bridge/devices entry refused: bad ieee_address %r", ieee)
            continue
        if not isinstance(name, str) or not 1 <= len(name) <= 255:
            log.warning("bridge/devices entry %s refused: bad friendly_name", ieee)
            continue
        try:
            devices.append(_device(d, ieee, name))
        except (AttributeError, TypeError, ValueError) as exc:
            log.warning("bridge/devices entry %s refused: %s", ieee, exc)
    return devices


def _device(d: dict[str, Any], ieee: str, name: str) -> DeviceInfo:
    definition = d.get("definition") or {}
    if not isinstance(definition, dict):
        raise ValueError("definition is not an object")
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
    return DeviceInfo(
        id=zigbee_id(ieee),
        friendly_name=name,
        type=_text(d, "type"),
        model=_text(definition, "model") or _text(d, "model_id"),
        vendor=_text(definition, "vendor") or _text(d, "manufacturer"),
        description=_text(definition, "description"),
        power_source=_text(d, "power_source"),
        supported=bool(d.get("supported", True)),
        interview_completed=bool(d.get("interview_completed", True)),
        disabled=bool(d.get("disabled", False)),
        properties=props,
    )


ZIGBEE = "zigbee:"
"""The namespace of every device Zigbee2MQTT reports (docs/specs/transports.md)."""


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
