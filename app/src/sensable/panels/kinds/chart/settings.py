# SPDX-License-Identifier: Apache-2.0
"""What a chart's lines and shade entries resolve to, and the rules a write and the switch
check them against (docs/specs/chart-panel.md, "What a panel may read")."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from sensable.panels.kind import Copied, PanelContext
from sensable.registry import NUMERIC, Device, check_property
from sensable.text import clean_text

from .models import (
    ChartLine,
    ChartLineOut,
    ChartSettings,
    ChartSettingsIn,
    ChartSettingsOut,
    ChartShadeOut,
)

AXES: tuple[Literal["left"], Literal["right"]] = ("left", "right")


@dataclass(frozen=True)
class Line:
    ref: ChartLine
    device: Device | None  # the known device the reference names, hidden or not
    unit: str | None
    axis: Literal["left", "right"] | None  # None when its unit is a third one, or unknown
    available: bool

    @property
    def device_ref(self) -> str:
        """The IEEE address, or the reference as written when it names no known device."""
        return self.device.id if self.device else self.ref.device


@dataclass(frozen=True)
class Shade:
    ref: str
    device: Device | None
    designation: Any  # the device's designation when its type is installed
    available: bool

    @property
    def device_ref(self) -> str:
        return self.device.id if self.device else self.ref


@dataclass(frozen=True)
class Chart:
    lines: list[Line]
    shade: list[Shade]

    @property
    def available(self) -> bool:
        return any(x.available for x in self.lines)


class ChartRules:
    """The rules a chart's lines must hold together, checked line by line in order: no line
    repeats an earlier one, and at most two distinct units, a property with none counting as
    one of its own."""

    def __init__(self) -> None:
        self.units: list[str | None] = []
        self.seen: set[tuple[str, str]] = set()

    def add(self, field: str, ref: str, dev: Device | None, prop: str) -> None:
        """``dev`` is the known device ``ref`` names, or None."""
        key = (dev.id if dev else ref, prop)
        if key in self.seen:
            raise ValueError(f"{field}: repeats an earlier line")
        self.seen.add(key)
        spec = dev.properties.get(prop) if dev else None
        if spec is None or spec.type not in NUMERIC:
            return
        if spec.unit not in self.units:
            if len(self.units) == 2:
                raise ValueError(f"{field}: a chart's lines have at most two units")
            self.units.append(spec.unit)


def resolve(ctx: PanelContext, s: ChartSettings) -> Chart:
    """Each line and shade entry with its device and whether it is available. Units are counted
    in line order over every line whose device reports the property as numeric, available or
    not; the first goes on the left axis, the second on the right."""
    units: list[str | None] = []
    seen: set[tuple[str, str]] = set()
    lines = []
    for ref in s.lines:
        dev = ctx.registry.get(ref.device)
        spec = dev.properties.get(ref.property) if dev else None
        numeric = spec is not None and spec.type in NUMERIC
        unit = spec.unit if spec else None
        if numeric and unit not in units:
            units.append(unit)
        index = units.index(unit) if numeric else 2
        key = (dev.id if dev else ref.device, ref.property)
        repeat = key in seen
        seen.add(key)
        axis = AXES[index] if index < 2 else None
        ok = ctx.visible(dev) and axis is not None and not repeat
        lines.append(Line(ref, dev, unit, axis, ok))
    shade = []
    picked: set[str] = set()
    for sref in s.shade:
        dev = ctx.registry.get(sref)
        d = ctx.designation(dev) if dev else None
        sid = dev.id if dev else sref
        ok = ctx.visible(dev) and d is not None and sid not in picked
        picked.add(sid)
        shade.append(Shade(sref, dev, d, ok))
    return Chart(lines, shade)


def out(ctx: PanelContext, view: Chart, admin: bool) -> ChartSettingsOut:
    """Unavailable entries are shown only to admins."""
    return ChartSettingsOut(
        lines=[
            ChartLineOut(
                device=x.device_ref,
                property=x.ref.property,
                label=x.ref.label,
                color=x.ref.color,
                available=x.available,
            )
            for x in view.lines
            if admin or x.available
        ],
        shade=[
            ChartShadeOut(
                device=x.device_ref,
                name=x.designation.name if x.designation else None,
                available=x.available,
            )
            for x in view.shade
            if admin or x.available
        ],
    )


def _visible(ctx: PanelContext, ref: str, field: str) -> Device:
    dev = ctx.registry.by_id.get(ref)
    if dev is None or not ctx.visible(dev):
        raise ValueError(
            f"{field}: {ref!r} is not the IEEE address of a visible device in the device list"
        )
    return dev


def write(ctx: PanelContext, s: ChartSettingsIn, old: ChartSettings | None) -> ChartSettings:
    """An entry equal to one ``old`` holds is kept even while it is unavailable; every other
    entry must be available."""
    held = {(x.device, x.property) for x in old.lines} if old else set()
    rules = ChartRules()
    lines = []
    for n, ln in enumerate(s.lines):
        field = f"lines.{n}"
        if (ln.device, ln.property) in held:
            dev = ctx.registry.by_id.get(ln.device)
        else:
            dev = _visible(ctx, ln.device, f"{field}.device")
            check_property(dev, ln.property, NUMERIC, f"{field}.property")
        label = ln.label
        if label is not None:
            try:
                label = clean_text(label, "label")
            except ValueError as exc:
                raise ValueError(f"{field}.label: {exc}") from None
        rules.add(field, ln.device, dev, ln.property)
        lines.append(ChartLine(device=ln.device, property=ln.property, label=label, color=ln.color))
    shade: list[str] = []
    for n, ref in enumerate(s.shade):
        field = f"shade.{n}"
        if ref in shade:
            raise ValueError(f"{field}: repeats an earlier entry")
        if old is None or ref not in old.shade:
            dev = _visible(ctx, ref, field)
            if ctx.designation(dev) is None:
                raise ValueError(f"{field}: {ref!r} carries no designation")
        shade.append(ref)
    return ChartSettings(lines=lines, shade=shade)


def copy(ctx: PanelContext, s: ChartSettings, at: str) -> Copied:
    """References resolved to IEEE addresses; a line or shade entry naming no device in the list
    is left out, and a panel left with no line is not copied."""
    catalog = [d for d in ctx.registry.by_id.values() if d.in_catalog]
    by_key = {k: d for d in catalog for k in (d.id, d.friendly_name)}
    unresolved_optional: list[str] = []
    invalid: list[str] = []
    rules = ChartRules()
    lines = []
    for n, ln in enumerate(s.lines):
        field = f"{at}.settings.lines.{n}"
        target = by_key.get(ln.device)
        if target is None:
            unresolved_optional.append(f"{field}.device")
            continue
        try:
            check_property(target, ln.property, NUMERIC, f"{field}.property")
        except ValueError as exc:
            invalid.append(str(exc))
        try:
            rules.add(field, target.id, target, ln.property)
        except ValueError as exc:
            invalid.append(str(exc))
        lines.append(ln.model_copy(update={"device": target.id}))
    shade: list[str] = []
    for n, ref in enumerate(s.shade):
        target = by_key.get(ref)
        if target is None:
            unresolved_optional.append(f"{at}.settings.shade.{n}")
        elif target.id in shade:
            invalid.append(f"{at}.settings.shade.{n}: repeats an earlier entry")
        else:
            shade.append(target.id)
    if not lines:
        return Copied(None, [f"{at}.settings.lines"], unresolved_optional, invalid)
    if invalid:
        return Copied(None, [], unresolved_optional, invalid)
    copied = ChartSettings(lines=lines, shade=shade)
    return Copied(copied, [], unresolved_optional, invalid)


def refs(s: ChartSettings) -> list[tuple[str, str]]:
    return [(f"lines.{n}.device", ln.device) for n, ln in enumerate(s.lines)] + [
        (f"shade.{n}", ref) for n, ref in enumerate(s.shade)
    ]
