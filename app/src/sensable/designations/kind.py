# SPDX-License-Identifier: Apache-2.0
"""What a designation type is, and how the core finds and validates one
(docs/specs/kind-add-ons.md, "Backend designation type")."""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ValidationError, ValidationInfo
from pydantic_core import InitErrorDetails, PydanticCustomError

from ..discovery import discover

if TYPE_CHECKING:
    from ..panels.kind import PanelContext
    from ..registry import Device

STATE_WINDOW = timedelta(days=7)  # stale-after when neither the device nor the site sets one

Period = tuple[datetime, datetime, bool]


@dataclass(frozen=True)
class DesignationType:
    """``Model`` is the config, database and API read shape, ``ModelIn`` the API write shape;
    both declare ``kind`` as the folder's name and carry ``name``."""

    kind: str
    Model: type[BaseModel]
    ModelIn: type[BaseModel]
    # A PATCH body's designation, checked against the device; ValueError names the field path.
    check: Callable[[Device, Any], BaseModel]
    # The switch's refusals for a config designation, paths below ``designation``.
    check_config: Callable[[Device, Any], list[str]]
    # Running periods in [start, end): (start, end, ongoing).
    periods: Callable[[PanelContext, Device, Any, datetime, datetime], Awaitable[list[Period]]]
    # Offered once per device kind an admin makes; ``Model`` and ``ModelIn`` then declare
    # ``device_kind``, the kind's id, which ``check`` copies (docs/specs/designation-kinds.md).
    kinded: bool = False


@functools.cache
def installed() -> list[DesignationType]:
    return discover("sensable.designations.types", "TYPE", models=("Model", "ModelIn"))


def from_context(info: ValidationInfo) -> dict[str, DesignationType]:
    """The types a validation was handed in its context (``types``), else discovery's."""
    given = (info.context or {}).get("types")
    return {t.kind: t for t in (installed() if given is None else given)}


def unknown_kind(names: list[str], plural: str, singular: str) -> PydanticCustomError:
    """The ``literal_error`` for a ``kind`` that names none of ``names``."""
    if not names:
        return PydanticCustomError("literal_error", f"No {singular} is installed")
    expected = ", ".join(repr(n) for n in names)
    return PydanticCustomError(
        "literal_error",
        f"Input should be one of the installed {plural}: {{expected}}",
        {"expected": expected},
    )


def _fail(loc: tuple[str, ...], err: Any, value: Any) -> ValidationError:
    return ValidationError.from_exception_data(
        "Designation", [InitErrorDetails(type=err, loc=loc, input=value)]
    )


def validate(value: Any, types: dict[str, DesignationType], model: str) -> BaseModel | None:
    """A designation (or None) validated with its type's ``model`` (``Model`` or ``ModelIn``).
    A missing, non-string or uninstalled ``kind`` fails alone at ``kind``."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise _fail((), "model_attributes_type", value)
    if "kind" not in value:
        raise _fail(("kind",), "missing", value)
    kind = value["kind"]
    if not isinstance(kind, str):
        raise _fail(("kind",), "string_type", kind)
    if kind not in types:
        raise _fail(
            ("kind",), unknown_kind(sorted(types), "designation types", "designation type"), kind
        )
    m: BaseModel = getattr(types[kind], model).model_validate(value, from_attributes=True)
    return m
