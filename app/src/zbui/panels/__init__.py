# SPDX-License-Identifier: Apache-2.0
"""Panels in effect, from the config or from the database (docs/specs/location-panels.md).

``Panels`` answers every panel in order, a location's panels, and one panel by id. Panels follow
the device settings switch: in database mode they come from an in-memory copy of the ``panels``
table, replaced only after a committed write (``DeviceSettingsAdmin``). What a panel's settings
mean is its kind's business (docs/specs/kind-add-ons.md); a stored panel whose kind is not
installed keeps its settings as stored JSON.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from ..config import Panel, SiteConfig
from .kind import PanelContext, PanelKind

if TYPE_CHECKING:
    from ..layout import Layout


class Panels:
    def __init__(
        self, cfg: SiteConfig, layout: Layout, ctx: PanelContext, kinds: dict[str, PanelKind]
    ) -> None:
        self.cfg = cfg
        self.layout = layout
        self.ctx = ctx
        self.kinds = kinds
        self._rows: list[Panel] = []

    def load(self, rows: Sequence[Panel]) -> None:
        self._rows = list(rows)

    @property
    def database(self) -> bool:
        return self.ctx.settings.database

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

    def kind(self, p: Panel) -> PanelKind | None:
        """The panel's kind, None when it is not installed."""
        return self.kinds.get(p.kind)

    def resolve(self, p: Panel) -> Any:
        """The kind's view of the panel: its entries and whether it is available."""
        kind = self.kinds[p.kind]
        return kind.resolve(self.ctx, p.settings)


def raw_settings(p: Panel) -> Any:
    s = p.settings
    return s.model_dump(mode="json") if isinstance(s, BaseModel) else s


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
                "settings": raw_settings(p),
            }
        )
    return rows


def panel_of_row(row: dict[str, Any], kinds: dict[str, PanelKind]) -> Panel:
    """A stored panel; its settings validated with its kind's model when the kind is installed,
    else kept as stored."""
    kind = kinds.get(row["kind"])
    settings = row["settings"]
    if kind is not None:
        settings = kind.Settings.model_validate(settings)
    return Panel.model_construct(
        kind=row["kind"],
        id=row["id"],
        location=row["location_id"],
        title=row["title"],
        settings=settings,
    )
