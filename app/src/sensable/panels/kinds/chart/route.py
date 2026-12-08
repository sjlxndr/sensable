# SPDX-License-Identifier: Apache-2.0
"""``GET /panels/{panel_id}/chart`` (docs/specs/chart-panel.md, "The chart route")."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from sensable.api.deps import query_window
from sensable.api.problems import ApiError
from sensable.api.schemas import PointOut
from sensable.panels.kind import PanelContext, context, this_panel

from .settings import resolve

CHART_WINDOW = timedelta(days=366)
CHART_RAW_LIMIT = 9000  # past this many readings in a raw window, a line is answered hourly


class IntervalOut(BaseModel):
    start: datetime
    end: datetime
    ongoing: bool = Field(
        description="Still running; `end` is then `to` or now, whichever is earlier."
    )


class ChartSeriesOut(BaseModel):
    device_id: str
    property: str
    label: str
    color: int | None = Field(description="Null: the color of the line's position.")
    unit: str | None
    axis: Literal["left", "right"]
    resolution: Literal["raw", "hour"]
    items: list[PointOut]


class ChartShadingOut(BaseModel):
    device_id: str
    name: str = Field(description="The designation's name, e.g. Heater.")
    intervals: list[IntervalOut] = Field(description="Running periods clipped to the window.")


class ChartOut(BaseModel):
    panel_id: str
    from_: datetime = Field(alias="from")
    to: datetime
    lines: list[ChartSeriesOut] = Field(description="Available lines, in the panel's order.")
    shade: list[ChartShadingOut] = Field(description="Available shade entries, in order.")

    model_config = {"populate_by_name": True}


router = APIRouter()


@router.get(
    "/chart",
    response_model=ChartOut,
    tags=["panels"],
    description="A chart panel's lines and shading in a window of up to 366 days: each line raw "
    "up to 2 days, else hourly, and hourly too past 9,000 raw readings. Only available lines and "
    "shade entries appear. 404 for an unavailable panel.",
)
async def panel_chart(
    p: Annotated[Any, Depends(this_panel)],
    ctx: Annotated[PanelContext, Depends(context)],
    from_: Annotated[datetime | None, Query(alias="from", description="RFC 3339.")] = None,
    to: Annotated[datetime | None, Query(description="RFC 3339; default now.")] = None,
) -> ChartOut:
    view = resolve(ctx, p.settings)
    if not view.available:
        raise ApiError(404, "panel's devices are unavailable")
    start, end = query_window(from_, to, ctx.now())
    if end - start > CHART_WINDOW:
        raise ApiError(422, f"window is longer than {CHART_WINDOW.days} days")
    shown = [x for x in view.lines if x.available]
    per_device = Counter(x.device_ref for x in shown)
    lines = []
    for x in shown:
        assert x.device is not None and x.axis is not None
        prop = x.ref.property
        res: Literal["raw", "hour"] = "raw" if end - start <= timedelta(days=2) else "hour"
        if res == "raw":
            pts = await ctx.storage.readings_raw(x.device.id, prop, start, end, CHART_RAW_LIMIT + 1)
            if len(pts) > CHART_RAW_LIMIT:
                res = "hour"
        if res == "hour":
            pts = await ctx.storage.readings_hourly(x.device.id, prop, start, end)
        label = x.ref.label or ctx.label(x.device)
        if x.ref.label is None and per_device[x.device_ref] > 1:
            label = f"{label} {prop}"
        lines.append(
            ChartSeriesOut(
                device_id=x.device.id,
                property=prop,
                label=label,
                color=x.ref.color,
                unit=x.unit,
                axis=x.axis,
                resolution=res,
                items=[
                    PointOut(ts=pt.ts, value=pt.value, min=pt.min, max=pt.max, count=pt.count)
                    for pt in pts
                ],
            )
        )
    shade = []
    for sh in view.shade:
        if not sh.available:
            continue
        assert sh.device is not None and sh.designation is not None
        d = sh.designation
        found = await ctx.designation_type(d).periods(ctx, sh.device, d, start, end)
        shade.append(
            ChartShadingOut(
                device_id=sh.device.id,
                name=d.name,
                intervals=[IntervalOut(start=a, end=b, ongoing=o) for a, b, o in found],
            )
        )
    return ChartOut(panel_id=p.id, from_=start, to=end, lines=lines, shade=shade)
