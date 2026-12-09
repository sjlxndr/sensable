# SPDX-License-Identifier: Apache-2.0
"""Property specs: how each value a device reports is read, shown and written.

A transport describes a device's properties when it can; a payload key it did not describe
gets a spec inferred from its value.
"""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field, replace
from typing import Any

# The access bitmask: reported in state, settable, and gettable on request.
REPORTED = 1
SETTABLE = 2
GETTABLE = 4

# Properties that describe the link/device rather than the environment.
DIAGNOSTIC = {"linkquality", "battery", "battery_low", "update", "update_available"}


@dataclass(slots=True)
class PropertySpec:
    property: str
    type: str  # numeric | binary | enum | text | list | composite | unknown
    name: str
    label: str | None = None
    unit: str | None = None
    access: int = REPORTED
    value_min: float | None = None
    value_max: float | None = None
    value_step: float | None = None
    value_on: Any = None
    value_off: Any = None
    values: list[Any] | None = None
    description: str | None = None
    category: str | None = None  # "config", "diagnostic" or None
    group: str | None = None  # parent composite/specific type, e.g. "switch"
    derived: bool = False  # computed by Sensable, not reported (sensable.derived); never stored

    @builtins.property
    def writable(self) -> bool:
        return bool(self.access & SETTABLE)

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
    id: str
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


# Where a property's spec comes from, below any admin override (docs/specs/transports.md).
SELF_DESCRIPTION = "self-description"
INFERENCE = "inference"
DERIVED = "derived"


def apply_override(spec: PropertySpec, fields: dict[str, Any]) -> PropertySpec:
    """``spec`` with an admin's override merged field by field; ``settable`` sets or clears the
    settable bit of ``access``."""
    changes = {k: v for k, v in fields.items() if k != "settable"}
    if "settable" in fields:
        changes["access"] = (
            spec.access | SETTABLE if fields["settable"] else spec.access & ~SETTABLE
        )
    return replace(spec, **changes)


def infer_spec(prop: str, value: Any) -> PropertySpec | None:
    """For payload keys with no property spec: store plain numbers, show everything else raw."""
    if isinstance(value, bool):
        return PropertySpec(property=prop, type="binary", name=prop, value_on=True, value_off=False)
    if isinstance(value, int | float):
        return PropertySpec(property=prop, type="numeric", name=prop)
    return None
