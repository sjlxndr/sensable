# SPDX-License-Identifier: Apache-2.0
"""A kinded designation type naming a property the device reports, running the whole window
(docs/specs/designation-kinds.md)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sensable.config import _Strict
from sensable.designations.kind import DesignationType
from sensable.panels.kind import PanelContext
from sensable.registry import Device


class ProbeKinded(_Strict):
    kind: Literal["probe_kinded"]
    device_kind: str
    name: str
    property: str


class ProbeKindedIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["probe_kinded"]
    device_kind: str
    name: str
    property: str


def check(dev: Device, d: ProbeKindedIn) -> ProbeKinded:
    if d.property not in dev.properties:
        raise ValueError(f"designation.property: {d.property!r} is not a property of the device")
    return ProbeKinded(
        kind="probe_kinded", device_kind=d.device_kind, name=d.name, property=d.property
    )


def check_config(dev: Device, d: ProbeKinded) -> list[str]:
    return []


async def periods(
    ctx: PanelContext, dev: Device, d: ProbeKinded, start: datetime, end: datetime
) -> list[tuple[datetime, datetime, bool]]:
    stop = min(end, ctx.now())
    return [(start, stop, True)] if stop > start else []


TYPE = DesignationType(
    kind="probe_kinded",
    Model=ProbeKinded,
    ModelIn=ProbeKindedIn,
    check=check,
    check_config=check_config,
    periods=periods,
    kinded=True,
)
