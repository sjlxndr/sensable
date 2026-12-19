# SPDX-License-Identifier: Apache-2.0
"""Property specs: how each value a device reports is read, shown and written.

A transport describes a device's properties when it can; a payload key it did not describe
gets a spec inferred from its value.
"""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field, replace
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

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


# ---------------------------------------------------------------- the checks of an override's fields
# Shared by an admin's override (the API) and a transport's self-description (the generic
# transport's meta), so both are typed and bounded alike (docs/specs/transports.md).

# Integers within the range a JavaScript number holds exactly; a larger one is read as a float.
_SAFE = 2**53
_Number = (
    Annotated[StrictInt, Field(ge=-_SAFE, le=_SAFE)]
    | Annotated[StrictFloat, Field(allow_inf_nan=False)]
)
_Positive = (
    Annotated[StrictInt, Field(gt=0, le=_SAFE)]
    | Annotated[StrictFloat, Field(gt=0, allow_inf_nan=False)]
)
_Text = Annotated[StrictStr, Field(min_length=1, max_length=64)]


class PropertyOverrideIn(BaseModel):
    """An admin's override of one property's spec: each field named replaces that field of the
    spec below it, and ``null`` overrides it to none (docs/specs/transports.md)."""

    model_config = ConfigDict(extra="forbid")

    label: Annotated[StrictStr, Field(min_length=1, max_length=60)] | None = None
    unit: Annotated[StrictStr, Field(min_length=1, max_length=16)] | None = None
    type: Literal["numeric", "binary", "enum", "text"] | None = None
    category: Literal["config", "diagnostic"] | None = None
    value_min: _Number | None = None
    value_max: _Number | None = None
    value_step: _Positive | None = None
    value_on: _Text | StrictBool | _Number | None = None
    value_off: _Text | StrictBool | _Number | None = None
    values: Annotated[list[_Text | _Number], Field(min_length=1, max_length=64)] | None = None
    settable: StrictBool | None = None

    @field_validator("type", "settable")
    @classmethod
    def _not_null(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("may not be null")
        return v

    @model_validator(mode="after")
    def _names_a_field(self) -> PropertyOverrideIn:
        if not self.model_fields_set:
            raise ValueError("an override names at least one field")
        return self

    def fields(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.model_fields_set}


def check_produced(fields: dict[str, Any], spec: PropertySpec) -> tuple[str, str] | None:
    """(field, reason) when ``fields``, merged into ``spec``, leave a spec they make invalid;
    None when it stands."""
    if (
        spec.value_min is not None
        and spec.value_max is not None
        and spec.value_min > spec.value_max
    ):
        return "value_max", "is below value_min"
    if spec.type == "binary" and (spec.value_on is None or spec.value_off is None):
        named = [f for f in ("value_on", "value_off", "type") if f in fields]
        if named:
            return named[0], "a binary property needs value_on and value_off"
    if spec.type == "enum" and not spec.values:
        enum_named = [f for f in ("values", "type") if f in fields]
        if enum_named:
            return enum_named[0], "an enum property needs values"
    return None
