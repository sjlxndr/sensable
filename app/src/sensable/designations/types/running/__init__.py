# SPDX-License-Identifier: Apache-2.0
"""Stub of the running designation type, for the red step."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

from sensable.config import _Strict
from sensable.designations.kind import DesignationType, Period
from sensable.panels.kind import PanelContext
from sensable.registry import Device


class Running(_Strict):
    kind: Literal["running"]
    device_kind: str
    name: str
    property: str
    above: float


class RunningIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["running"]
    device_kind: str
    name: str
    property: str
    above: float


def check(dev: Device, d: RunningIn) -> Running:
    return Running(**d.model_dump())


def check_config(dev: Device, d: Running) -> list[str]:
    return []


async def periods(
    ctx: PanelContext, dev: Device, d: Running, start: datetime, end: datetime
) -> list[Period]:
    return []


TYPE = DesignationType(
    kind="running",
    Model=Running,
    ModelIn=RunningIn,
    check=check,
    check_config=check_config,
    periods=periods,
    kinded=True,
)
