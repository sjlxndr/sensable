# SPDX-License-Identifier: Apache-2.0
"""Panels in effect, from the config or from the database (docs/specs/location-panels.md).

``Panels`` answers every panel in order, a location's panels, one panel by id, and what each of
a panel's lines and shade entries resolves to (docs/specs/chart-panel.md, "What a panel may
read"). Panels follow the device settings switch: in database mode they come from an in-memory
copy of the ``panels`` table, replaced only after a committed write (``DeviceSettingsAdmin``).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from .config import ChartLine, Designation, Panel, SiteConfig

if TYPE_CHECKING:
    from .device_settings import DeviceSettings
    from .layout import Layout
    from .registry import Device, Registry


NUMERIC = ("numeric",)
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
    designation: Designation | None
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


class Panels:
    def __init__(
        self, cfg: SiteConfig, layout: Layout, settings: DeviceSettings, registry: Registry
    ) -> None:
        self.cfg = cfg
        self.layout = layout
        self.settings = settings
        self.registry = registry
        self._rows: list[Panel] = []

    def load(self, rows: Sequence[Panel]) -> None:
        self._rows = list(rows)

    @property
    def database(self) -> bool:
        return self.settings.database

    @property
    def stored(self) -> list[Panel]:
        """The database's panels, each location's in position order."""
        return list(self._rows)

    def _source(self) -> list[Panel]:
        return self._rows if self.database else self.cfg.panels

    def all(self) -> list[Panel]:
        """Location by location in the layout's order, then the unplaced ones by id."""
        order = {loc.id: i for i, loc in enumerate(self.layout.locations)}
        src = self._source()
        placed = sorted((p for p in src if p.location in order), key=lambda p: order[p.location])
        unplaced = sorted((p for p in src if p.location not in order), key=lambda p: p.id)
        return placed + unplaced

    def of(self, loc_id: str) -> list[Panel]:
        return [p for p in self._source() if p.location == loc_id]

    def get(self, panel_id: str) -> Panel | None:
        return next((p for p in self._source() if p.id == panel_id), None)

    def placed(self, p: Panel) -> bool:
        return self.layout.find(p.location) is not None

    def visible(self, dev: Device | None) -> bool:
        """In the device list and not hidden."""
        return dev is not None and dev.in_catalog and not self.settings.hidden(dev)

    def resolve(self, p: Panel) -> Chart:
        """Each line and shade entry with its device and whether it is available. Units are
        counted in line order over every line whose device reports the property as numeric,
        available or not; the first goes on the left axis, the second on the right."""
        units: list[str | None] = []
        seen: set[tuple[str, str]] = set()
        lines = []
        for ref in p.settings.lines:
            dev = self.registry.get(ref.device)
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
            ok = self.visible(dev) and axis is not None and not repeat
            lines.append(Line(ref, dev, unit, axis, ok))
        shade = []
        picked: set[str] = set()
        for sref in p.settings.shade:
            dev = self.registry.get(sref)
            d = self.settings.of(dev).designation if dev else None
            sid = dev.id if dev else sref
            ok = self.visible(dev) and d is not None and sid not in picked
            picked.add(sid)
            shade.append(Shade(sref, dev, d, ok))
        return Chart(lines, shade)


def panel_rows(panels: Sequence[Panel]) -> list[dict[str, Any]]:
    """Table rows, each panel's position counted within its location."""
    seen: dict[str, int] = {}
    rows = []
    for p in panels:
        pos = seen.get(p.location, 0)
        seen[p.location] = pos + 1
        rows.append(
            {
                "id": p.id,
                "kind": p.kind,
                "location_id": p.location,
                "position": pos,
                "title": p.title,
                "settings": p.settings.model_dump(mode="json"),
            }
        )
    return rows


def panel_of_row(row: dict[str, Any]) -> Panel:
    return Panel.model_validate(
        {
            "kind": row["kind"],
            "id": row["id"],
            "location": row["location_id"],
            "title": row["title"],
            "settings": row["settings"],
        }
    )
