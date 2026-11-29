# SPDX-License-Identifier: Apache-2.0
"""Dew point and absolute humidity derived from temperature and humidity (ADR-0019).

The rules are in docs/specs/derived-humidity.md. The backfill migration keeps its own copy of
the formula, so a change here applies to new readings only.
"""

from __future__ import annotations

import math
from typing import Any

from .catalog import ACCESS_STATE, PropertySpec

DEW_POINT = "dew_point"
ABSOLUTE_HUMIDITY = "absolute_humidity"
TEMPERATURE = "temperature"
HUMIDITY = "humidity"

# Magnus formula over water, Sonntag constants; they hold from -45 to 60 °C.
_A, _B, _ES0 = 17.62, 243.12, 6.112
T_MIN, T_MAX = -45.0, 60.0
# A calibrated sensor can overshoot at saturation; above this it is a fault.
RH_CLAMP = 105.0

_SPECS = {
    DEW_POINT: PropertySpec(
        property=DEW_POINT,
        type="numeric",
        name=DEW_POINT,
        label="Dew point",
        unit="°C",
        access=ACCESS_STATE,
        derived=True,
    ),
    ABSOLUTE_HUMIDITY: PropertySpec(
        property=ABSOLUTE_HUMIDITY,
        type="numeric",
        name=ABSOLUTE_HUMIDITY,
        label="Absolute humidity",
        unit="g/m³",
        access=ACCESS_STATE,
        derived=True,
    ),
}


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
        return None
    return float(v)


def compute(t: Any, rh: Any) -> dict[str, float | None]:
    """Each derived value from temperature (°C) and relative humidity (%), None when refused."""
    out: dict[str, float | None] = {DEW_POINT: None, ABSOLUTE_HUMIDITY: None}
    tc, h = _number(t), _number(rh)
    if tc is None or h is None or h <= 0 or h > RH_CLAMP or not T_MIN <= tc <= T_MAX:
        return out
    e = _ES0 * math.exp(_A * tc / (_B + tc)) * min(h, 100.0) / 100
    g = math.log(e / _ES0)
    td = round(_B * g / (_A - g), 2)
    out[DEW_POINT] = td if td >= T_MIN else None
    out[ABSOLUTE_HUMIDITY] = round(216.7 * e / (273.15 + tc), 2)
    return out


def _is_input(spec: PropertySpec | None, unit: str) -> bool:
    return spec is not None and spec.type == "numeric" and spec.unit == unit


def with_derived(props: dict[str, PropertySpec]) -> dict[str, PropertySpec]:
    """``props`` with the derived specs the device gets, placed directly after humidity."""
    if not (_is_input(props.get(TEMPERATURE), "°C") and _is_input(props.get(HUMIDITY), "%")):
        return props
    out: dict[str, PropertySpec] = {}
    for key, spec in props.items():
        out[key] = spec
        if key == HUMIDITY:
            out.update({k: s for k, s in _SPECS.items() if k not in props})
    return out


def derived_keys(props: dict[str, PropertySpec]) -> list[str]:
    return [k for k, s in props.items() if s.derived]


def derive(props: dict[str, PropertySpec], payload: dict[str, Any]) -> dict[str, float | None]:
    """The device's derived values for one message; None for each one it cannot give."""
    keys = derived_keys(props)
    if not keys:
        return {}
    values = compute(payload.get(TEMPERATURE), payload.get(HUMIDITY))
    return {k: values[k] for k in keys}
