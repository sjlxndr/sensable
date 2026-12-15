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

from ..discovery import DiscoveryError, discover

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
    """The installed types. Fails naming the folder of a kinded type whose models do not both
    declare ``device_kind``."""
    package = "sensable.designations.types"
    found: list[DesignationType] = discover(package, "TYPE", models=("Model", "ModelIn"))
    for t in found:
        lacking = [m.__name__ for m in (t.Model, t.ModelIn) if "device_kind" not in m.model_fields]
        if t.kinded and lacking:
            raise DiscoveryError(
                f"{package}.{t.kind}: its TYPE is kinded, so {' and '.join(lacking)} must "
                "declare device_kind"
            )
    return found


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


def validate(
    value: Any, types: dict[str, DesignationType], model: str, *, config: bool = False
) -> BaseModel | None:
    """A designation (or None) validated with its type's ``model`` (``Model`` or ``ModelIn``).
    A missing, non-string or uninstalled ``kind`` fails alone at ``kind``, as does a kinded type
    in the config file (``config``), where no device kind can be checked; ``device_kind`` on a
    type that is not kinded fails alone at ``device_kind``, whatever the type's model does with
    extra fields (docs/specs/designation-kinds.md, Behaviors 14 and 17)."""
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
    t = types[kind]
    if config and t.kinded:
        err = PydanticCustomError(
            "kinded_in_config", "a kind made in Sensable cannot be set in the config file"
        )
        raise _fail(("kind",), err, kind)
    if "device_kind" in value and not t.kinded:
        err = PydanticCustomError("not_kinded", "only a kind made in Sensable takes one")
        raise _fail(("device_kind",), err, value["device_kind"])
    m: BaseModel = getattr(t, model).model_validate(value, from_attributes=True)
    return m
