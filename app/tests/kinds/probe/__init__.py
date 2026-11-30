# SPDX-License-Identifier: Apache-2.0
"""A panel kind of device references: ``lines`` (a device and a property each) and ``shade``
(devices whose designation's running periods it answers)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from zbui.api.deps import Viewer
from zbui.panels.kind import Copied, PanelContext, PanelKind, context, this_panel

from zbui.config import _Strict
from zbui.registry import Device


class ProbeLine(_Strict):
    device: str
    property: str


class ProbeSettings(_Strict):
    lines: list[ProbeLine] = Field(min_length=1)
    shade: list[str] = Field(default_factory=list)


class ProbeLineIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device: str
    property: str


class ProbeSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lines: list[ProbeLineIn] = Field(min_length=1)
    shade: list[str] = Field(default_factory=list)


class ProbeLineOut(BaseModel):
    device: str
    property: str
    available: bool


class ProbeShadeOut(BaseModel):
    device: str
    name: str | None
    available: bool


class ProbeSettingsOut(BaseModel):
    lines: list[ProbeLineOut]
    shade: list[ProbeShadeOut]


@dataclass(frozen=True)
class Entry:
    ref: str
    device: Device | None
    property: str | None
    name: str | None
    available: bool


@dataclass(frozen=True)
class View:
    lines: list[Entry]
    shade: list[Entry]

    @property
    def available(self) -> bool:
        return any(x.available for x in self.lines)


def _id(e: Entry) -> str:
    return e.device.id if e.device else e.ref


def resolve(ctx: PanelContext, s: ProbeSettings) -> View:
    lines = []
    for ln in s.lines:
        dev = ctx.registry.get(ln.device)
        lines.append(Entry(ln.device, dev, ln.property, None, ctx.visible(dev)))
    shade = []
    for ref in s.shade:
        dev = ctx.registry.get(ref)
        d = ctx.designation(dev) if dev else None
        shade.append(
            Entry(ref, dev, None, d.name if d else None, ctx.visible(dev) and d is not None)
        )
    return View(lines, shade)


def out(ctx: PanelContext, v: View, admin: bool) -> ProbeSettingsOut:
    return ProbeSettingsOut(
        lines=[
            ProbeLineOut(device=_id(x), property=x.property or "", available=x.available)
            for x in v.lines
            if admin or x.available
        ],
        shade=[
            ProbeShadeOut(device=_id(x), name=x.name, available=x.available)
            for x in v.shade
            if admin or x.available
        ],
    )


def _visible(ctx: PanelContext, ref: str, field: str) -> Device:
    dev = ctx.registry.by_id.get(ref)
    if dev is None or not ctx.visible(dev):
        raise ValueError(f"{field}: {ref!r} is not a visible device")
    return dev


def write(ctx: PanelContext, s: ProbeSettingsIn, old: ProbeSettings | None) -> ProbeSettings:
    held = {(x.device, x.property) for x in old.lines} if old else set()
    for n, ln in enumerate(s.lines):
        if (ln.device, ln.property) not in held:
            _visible(ctx, ln.device, f"lines.{n}.device")
    for n, ref in enumerate(s.shade):
        if old is None or ref not in old.shade:
            dev = _visible(ctx, ref, f"shade.{n}")
            if ctx.designation(dev) is None:
                raise ValueError(f"shade.{n}: {ref!r} carries no designation")
    return ProbeSettings.model_validate(s.model_dump())


def copy(ctx: PanelContext, s: ProbeSettings, at: str) -> Copied:
    catalog = [d for d in ctx.registry.by_id.values() if d.in_catalog]
    by_key = {k: d for d in catalog for k in (d.id, d.friendly_name)}
    optional: list[str] = []
    lines = []
    for n, ln in enumerate(s.lines):
        dev = by_key.get(ln.device)
        if dev is None:
            optional.append(f"{at}.settings.lines.{n}.device")
        else:
            lines.append(ProbeLine(device=dev.id, property=ln.property))
    shade = []
    for n, ref in enumerate(s.shade):
        dev = by_key.get(ref)
        if dev is None:
            optional.append(f"{at}.settings.shade.{n}")
        else:
            shade.append(dev.id)
    if not lines:
        return Copied(None, [f"{at}.settings.lines"], optional)
    return Copied(ProbeSettings(lines=lines, shade=shade), [], optional)


def refs(s: ProbeSettings) -> list[tuple[str, str]]:
    return [(f"lines.{n}.device", x.device) for n, x in enumerate(s.lines)] + [
        (f"shade.{n}", x) for n, x in enumerate(s.shade)
    ]


router = APIRouter()


@router.get("/probe", tags=["panels"])
async def probe_route(
    _: Viewer,
    p: Annotated[Any, Depends(this_panel)],
    ctx: Annotated[PanelContext, Depends(context)],
) -> dict[str, Any]:
    v = resolve(ctx, p.settings)
    now = ctx.now()
    shade = []
    for x in v.shade:
        if not x.available:
            continue
        assert x.device is not None
        d = ctx.designation(x.device)
        assert d is not None
        found = await ctx.designation_type(d).periods(
            ctx, x.device, d, now - timedelta(hours=1), now
        )
        shade.append({"device_id": x.device.id, "name": d.name, "periods": len(found)})
    return {
        "panel_id": p.id,
        "now": now.isoformat(),
        "lines": [_id(x) for x in v.lines if x.available],
        "shade": shade,
    }


KIND = PanelKind(
    kind="probe",
    Settings=ProbeSettings,
    SettingsIn=ProbeSettingsIn,
    SettingsOut=ProbeSettingsOut,
    resolve=resolve,
    out=out,
    write=write,
    copy=copy,
    refs=refs,
    router=router,
)
