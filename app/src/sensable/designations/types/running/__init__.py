# SPDX-License-Identifier: Apache-2.0
"""The running designation: what a device is, one of the device kinds an admin makes, running
while a stored property reads above a threshold (docs/specs/designation-kinds.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from sensable.config import _Strict, _text
from sensable.designations.kind import DesignationType, Period
from sensable.designations.running import PROPERTY_TYPES, running
from sensable.panels.kind import PanelContext
from sensable.registry import Device, check_property
from sensable.text import clean_text

NEEDS = "a kind needs a device that reports a number or an on/off value"


def stored(dev: Device) -> bool:
    """The device has a numeric or binary property that is not derived, so has readings."""
    return any(p.type in PROPERTY_TYPES and not p.derived for p in dev.properties.values())


class Running(_Strict):
    """What the device is, running while a property reads above a threshold."""

    kind: Literal["running"]
    device_kind: str = Field(description="The id of a device kind made in Sensable.")
    name: Annotated[str, AfterValidator(_text("name"))] = Field(
        description="What the device is called on charts, e.g. Porch light. Trimmed; 1 to 60 "
        "characters."
    )
    property: str = Field(description="A stored numeric or binary property of the device.")
    above: float = Field(
        allow_inf_nan=False,
        description="Running while the latest reading is strictly above this, in the property's "
        "stored unit (binary properties are stored as 1/0).",
    )


class RunningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["running"]
    device_kind: str = Field(description="The id of a device kind (`GET /device-kinds`).")
    name: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    property: str = Field(description="A numeric or binary property of the device, not derived.")
    above: float = Field(
        allow_inf_nan=False,
        description="Running while the latest reading is strictly above this, in the "
        "property's stored unit.",
    )


def check(dev: Device, d: RunningIn) -> Running:
    if not stored(dev):
        raise ValueError(f"designation: {NEEDS}")
    try:
        name = clean_text(d.name, "name")
    except ValueError as exc:
        raise ValueError(f"designation.name: {exc}") from None
    check_property(dev, d.property, PROPERTY_TYPES, "designation.property")
    if dev.properties[d.property].derived:
        raise ValueError(
            f"designation.property: {d.property} is computed by Sensable and has no readings"
        )
    return Running(
        kind=d.kind, device_kind=d.device_kind, name=name, property=d.property, above=d.above
    )


def check_config(dev: Device, d: Running) -> list[str]:
    """Core refuses a kinded designation in the config file before a switch could copy one."""
    return []


async def periods(
    ctx: PanelContext, dev: Device, d: Running, start: datetime, end: datetime
) -> list[Period]:
    return await running(
        ctx.storage, dev.id, d.property, d.above, start, end, ctx.now(), ctx.stale(dev)
    )


TYPE = DesignationType(
    kind="running",
    Model=Running,
    ModelIn=RunningIn,
    check=check,
    check_config=check_config,
    periods=periods,
    kinded=True,
)
