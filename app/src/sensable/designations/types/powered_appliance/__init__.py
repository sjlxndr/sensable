# SPDX-License-Identifier: Apache-2.0
"""The powered-appliance designation: an appliance a device supplies, running while a property
reads above a threshold (docs/specs/chart-panel.md, "Running periods")."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

from sensable.config import _Strict, _text
from sensable.designations.kind import DesignationType, Period
from sensable.panels.kind import PanelContext
from sensable.registry import Device, check_property
from sensable.text import clean_text

from .cycles import running

PROPERTY_TYPES = ("numeric", "binary")
NEEDS_POWER = "a powered appliance needs a device that supplies power (a switch)"


def supplies_power(dev: Device) -> bool:
    """Zigbee2MQTT exposes a switch for the device (docs/specs/designation-applies.md)."""
    return any(p.group == "switch" for p in dev.properties.values())


class PoweredAppliance(_Strict):
    """An appliance a device supplies, running while a property reads above a threshold
    (docs/specs/chart-panel.md)."""

    kind: Literal["powered_appliance"]
    name: Annotated[str, AfterValidator(_text("name"))] = Field(
        description="What the appliance is called, e.g. Heater. Trimmed; 1 to 60 characters."
    )
    property: str = Field(description="A numeric or binary property the device reports.")
    above: float = Field(
        allow_inf_nan=False,
        description="Running while the latest reading is strictly above this, in the property's "
        "stored unit (watts for power; binary properties are stored as 1/0).",
    )


class PoweredApplianceIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["powered_appliance"]
    name: str = Field(description="Trimmed; 1 to 60 characters with no control characters.")
    property: str = Field(description="A numeric or binary property of the device.")
    above: float = Field(
        allow_inf_nan=False,
        description="Running while the latest reading is strictly above this, in the "
        "property's stored unit.",
    )


def check(dev: Device, d: PoweredApplianceIn) -> PoweredAppliance:
    if not supplies_power(dev):
        raise ValueError(f"designation: {NEEDS_POWER}")
    try:
        name = clean_text(d.name, "name")
    except ValueError as exc:
        raise ValueError(f"designation.name: {exc}") from None
    check_property(dev, d.property, PROPERTY_TYPES, "designation.property")
    return PoweredAppliance(kind=d.kind, name=name, property=d.property, above=d.above)


def check_config(dev: Device, d: PoweredAppliance) -> list[str]:
    if not supplies_power(dev):
        return [f"kind: {NEEDS_POWER}"]
    try:
        check_property(dev, d.property, PROPERTY_TYPES, "property")
    except ValueError as exc:
        return [str(exc)]
    return []


async def periods(
    ctx: PanelContext, dev: Device, d: PoweredAppliance, start: datetime, end: datetime
) -> list[Period]:
    return await running(
        ctx.storage, dev.id, d.property, d.above, start, end, ctx.now(), ctx.stale(dev)
    )


TYPE = DesignationType(
    kind="powered_appliance",
    Model=PoweredAppliance,
    ModelIn=PoweredApplianceIn,
    check=check,
    check_config=check_config,
    periods=periods,
)
