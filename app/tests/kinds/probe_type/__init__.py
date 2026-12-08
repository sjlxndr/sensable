# SPDX-License-Identifier: Apache-2.0
"""A designation type naming a property the device reports, running the whole window."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sensable.config import _Strict
from sensable.designations.kind import DesignationType
from sensable.panels.kind import PanelContext
from sensable.registry import Device


class ProbeType(_Strict):
    kind: Literal["probe_type"]
    name: str
    property: str


class ProbeTypeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["probe_type"]
    name: str
    property: str


def check(dev: Device, d: ProbeTypeIn) -> ProbeType:
    if d.property not in dev.properties:
        raise ValueError(f"designation.property: {d.property!r} is not a property of the device")
    return ProbeType(kind="probe_type", name=d.name, property=d.property)


def check_config(dev: Device, d: ProbeType) -> list[str]:
    if d.property not in dev.properties:
        return [f"property: {d.property!r} is not a property of the device"]
    return []


async def periods(
    ctx: PanelContext, dev: Device, d: ProbeType, start: datetime, end: datetime
) -> list[tuple[datetime, datetime, bool]]:
    stop = min(end, ctx.now())
    return [(start, stop, True)] if stop > start else []


TYPE = DesignationType(
    kind="probe_type",
    Model=ProbeType,
    ModelIn=ProbeTypeIn,
    check=check,
    check_config=check_config,
    periods=periods,
)
