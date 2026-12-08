# SPDX-License-Identifier: Apache-2.0
"""Settings on Zigbee2MQTT devices: config exposes it both reports and writes (ADR-0026)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from ..catalog import ACCESS_SET, ACCESS_STATE, PropertySpec
from . import TOLERANCE, Setting, SettingType

if TYPE_CHECKING:
    from ..registry import Device

TYPES: dict[str, SettingType] = {"numeric": "number", "binary": "boolean", "enum": "choice"}


def _setting_type(spec: PropertySpec) -> SettingType | None:
    if spec.category != "config" or spec.derived:
        return None
    if not (spec.access & ACCESS_STATE and spec.access & ACCESS_SET):
        return None
    if spec.type == "binary" and (spec.value_on is None or spec.value_off is None):
        return None
    return TYPES.get(spec.type)


class Zigbee2MQTT:
    """Writes ``<base>/<name>/set`` through ``publish``, which raises ``RuntimeError`` when MQTT
    is down."""

    def __init__(self, publish: Callable[[str, dict[str, Any]], Awaitable[None]]) -> None:
        self.publish = publish

    def handles(self, device: Device) -> bool:
        return device.in_catalog

    def settings(self, device: Device) -> list[Setting]:
        out = []
        for spec in device.properties.values():
            kind = _setting_type(spec)
            if kind is None:
                continue
            out.append(
                Setting(
                    key=spec.property,
                    label=spec.label or spec.name,
                    type=kind,
                    min=spec.value_min if kind == "number" else None,
                    max=spec.value_max if kind == "number" else None,
                    step=spec.value_step if kind == "number" else None,
                    unit=spec.unit if kind == "number" else None,
                    choices=list(spec.values or []) if kind == "choice" else None,
                    description=spec.description,
                    value=self._value(spec, kind, device.state.get(spec.property)),
                )
            )
        return out

    @staticmethod
    def _value(spec: PropertySpec, kind: SettingType, raw: Any) -> Any:
        if kind == "boolean":
            if raw == spec.value_on:
                return True
            if raw == spec.value_off:
                return False
            return None
        return raw

    async def write(self, device: Device, key: str, value: Any) -> None:
        spec = device.properties[key]
        if spec.type == "binary":
            value = spec.value_on if value else spec.value_off
        await self.publish(device.friendly_name, {key: value})

    def confirms(self, device: Device, key: str, value: Any, report: dict[str, Any]) -> bool:
        if key not in report:
            return False
        spec = device.properties.get(key)
        if spec is None:
            return False
        got = report[key]
        if spec.type == "binary":
            return bool(got == (spec.value_on if value else spec.value_off))
        if spec.type == "numeric":
            if isinstance(got, bool) or not isinstance(got, int | float):
                return False
            if spec.value_step:
                return abs(got - value) < spec.value_step / 2
            return abs(got - value) <= TOLERANCE * max(1.0, abs(value))
        return bool(got == value)
