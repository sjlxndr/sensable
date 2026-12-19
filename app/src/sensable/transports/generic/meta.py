# SPDX-License-Identifier: Apache-2.0
"""A generic device's self-description, its ``meta`` message (docs/specs/transports.md, "The
meta's fields"). Each property entry is checked as an admin's override is, by the same model."""

from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from ...alert_config import MAX_PROPERTY
from ...properties import (
    REPORTED,
    SETTABLE,
    DeviceInfo,
    PropertyOverrideIn,
    PropertySpec,
    check_produced,
)
from ...text import CONTROL, clean_text
from .. import ParseError

MAX_PROPERTIES = 64
_Text = Annotated[StrictStr, Field(min_length=1, max_length=64)]


def property_name(key: Any) -> bool:
    """Whether ``key`` is a property name Sensable takes: 1 to 64 characters, no control
    character."""
    return isinstance(key, str) and 1 <= len(key) <= MAX_PROPERTY and not CONTROL.search(key)


class MetaProperty(PropertyOverrideIn):
    """One described property: ``property`` and ``type``, and any field an override takes."""

    property: Annotated[StrictStr, Field(min_length=1, max_length=MAX_PROPERTY)]
    type: Literal["numeric", "binary", "enum", "text"]

    @field_validator("property")
    @classmethod
    def _plain(cls, v: str) -> str:
        if not property_name(v):
            raise ValueError("must not contain control characters")
        return v

    def spec(self) -> PropertySpec:
        """The described spec; ``ValueError`` naming the field when it is invalid as a whole.
        A field given as null reads as left out."""
        named = {
            k: getattr(self, k)
            for k in self.model_fields_set
            if k != "property" and getattr(self, k) is not None
        }
        settable = named.pop("settable", False)
        spec = PropertySpec(
            property=self.property,
            name=self.property,
            access=REPORTED | SETTABLE if settable else REPORTED,
            **named,
        )
        invalid = check_produced(named, spec)
        if invalid is not None:
            raise ValueError(f"{self.property}: {invalid[0]} {invalid[1]}")
        return spec


class Meta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: StrictStr | None = None
    model: _Text | None = None
    vendor: _Text | None = None
    power_source: Literal["battery", "mains"] | None = None
    delayed_writes: StrictBool | None = None
    properties: Annotated[list[MetaProperty], Field(max_length=MAX_PROPERTIES)] | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str | None) -> str | None:
        return None if v is None else clean_text(v, "name")

    @field_validator("delayed_writes")
    @classmethod
    def _immediate(cls, v: bool | None) -> bool | None:
        if v is True:
            raise ValueError("delayed writes are not supported")
        return v

    @model_validator(mode="after")
    def _each_once(self) -> Meta:
        names = [p.property for p in self.properties or []]
        twice = sorted({n for n in names if names.count(n) > 1})
        if twice:
            raise ValueError(f"properties named twice: {', '.join(twice)}")
        return self


def read_meta(device_id: str, segment: str, payload: bytes) -> DeviceInfo:
    """The device a meta message describes; ``ParseError`` for one outside the schema."""
    try:
        meta = Meta.model_validate(json.loads(payload))
        specs = {p.property: p.spec() for p in meta.properties or []}
    except (UnicodeDecodeError, ValueError, ValidationError) as exc:
        raise ParseError(f"invalid meta: {exc}") from exc
    return DeviceInfo(
        id=device_id,
        friendly_name=meta.name or segment,
        model=meta.model,
        vendor=meta.vendor,
        power_source=meta.power_source,
        properties=specs,
    )
