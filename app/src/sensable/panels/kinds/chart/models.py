# SPDX-License-Identifier: Apache-2.0
"""A chart's settings as the config file and database hold them, and as the API writes and reads
them (docs/specs/chart-panel.md)."""

from __future__ import annotations

from typing import Annotated, Any

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SerializerFunctionWrapHandler,
    StrictInt,
    field_validator,
    model_serializer,
)

from sensable.config import _Strict, _text

MAX_LINES = 16
MAX_SHADE = 8
PALETTE = 8  # line colors, `--chart-1` to `--chart-8` in web/src/panels/kinds/chart/chart.css

Color = Annotated[StrictInt, Field(ge=1, le=PALETTE)]
COLOR = "A palette color, 1 to 8; null or omitted for the color of the line's position."


class ChartLine(_Strict):
    device: str = Field(description="Friendly name or IEEE address.")
    property: str = Field(description="A numeric property the device reports.")
    label: Annotated[str, AfterValidator(_text("label"))] | None = Field(
        None, description="Default: the device's label. Trimmed; 1 to 60 characters."
    )
    color: Color | None = Field(None, description=COLOR)

    @model_serializer(mode="wrap")
    def _no_null_color(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        """A line with no color is stored as it was before colors existed."""
        out: dict[str, Any] = handler(self)
        if out.get("color") is None:
            out.pop("color", None)
        return out


class ChartSettings(_Strict):
    """Lines and shading on one time axis (docs/specs/chart-panel.md)."""

    lines: list[ChartLine] = Field(
        min_length=1,
        max_length=MAX_LINES,
        description="Drawn in this order; at most two distinct units across them.",
    )
    shade: list[str] = Field(
        default_factory=list,
        max_length=MAX_SHADE,
        description="Devices whose designation's running periods are shaded: friendly names or "
        "IEEE addresses.",
    )

    @field_validator("lines")
    @classmethod
    def _unique_lines(cls, v: list[ChartLine]) -> list[ChartLine]:
        seen = [(x.device, x.property) for x in v]
        for i, key in enumerate(seen):
            if key in seen[:i]:
                raise ValueError(f"lines.{i} repeats an earlier line")
        return v

    @field_validator("shade")
    @classmethod
    def _unique_shade(cls, v: list[str]) -> list[str]:
        for i, ref in enumerate(v):
            if ref in v[:i]:
                raise ValueError(f"shade.{i} repeats an earlier entry")
        return v


class _Forbid(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChartLineIn(_Forbid):
    device: str = Field(description="IEEE address of a visible device in the device list.")
    property: str = Field(description="A numeric property of the device.")
    label: str | None = Field(
        None, description="Trimmed; 1 to 60 characters. Omit for the device's label."
    )
    color: Color | None = Field(None, description=COLOR)


class ChartSettingsIn(_Forbid):
    lines: list[ChartLineIn] = Field(
        min_length=1,
        max_length=MAX_LINES,
        description="Each a different device and property, with at most two units among them.",
    )
    shade: list[str] = Field(
        default_factory=list,
        max_length=MAX_SHADE,
        description="IEEE addresses of visible devices carrying a designation, each once.",
    )


class ChartLineOut(BaseModel):
    device: str = Field(
        description="IEEE address; as written in config/sensable.yaml when it names no known device."
    )
    property: str
    label: str | None
    color: int | None = Field(description="Null: the color of the line's position.")
    available: bool = Field(description="Only admins read an unavailable line.")


class ChartShadeOut(BaseModel):
    device: str = Field(
        description="IEEE address; as written in config/sensable.yaml when it names no known device."
    )
    name: str | None = Field(description="The designation's name; null when it has none.")
    available: bool = Field(description="Only admins read an unavailable entry.")


class ChartSettingsOut(BaseModel):
    lines: list[ChartLineOut]
    shade: list[ChartShadeOut]
