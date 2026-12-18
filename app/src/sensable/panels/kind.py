# SPDX-License-Identifier: Apache-2.0
"""What a panel kind is, the context the core hands it, and how the core finds one
(docs/specs/kind-add-ons.md, "Backend panel kind")."""

from __future__ import annotations

import functools
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, Request
from pydantic import BaseModel, ValidationInfo

from ..designations.kind import STATE_WINDOW, DesignationType, unknown_kind
from ..discovery import discover

if TYPE_CHECKING:
    from ..alert_config import AlertConfig
    from ..config import Panel, SiteConfig
    from ..device_settings import DeviceSettings
    from ..registry import Device, Registry
    from ..storage.repo import Storage


def utcnow() -> datetime:
    """The panel routes' clock."""
    return datetime.now(UTC)


@dataclass(frozen=True)
class Copied:
    """A config panel's settings as the switch copies them, None when it is not copied, and the
    entries it adds to the switch's lists, with full paths."""

    settings: BaseModel | None
    unresolved: list[str] = field(default_factory=list)
    unresolved_optional: list[str] = field(default_factory=list)
    invalid: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PanelKind:
    kind: str
    Settings: type[BaseModel]  # as the config file and the database hold it
    SettingsIn: type[BaseModel]  # the API's write shape of ``settings``
    SettingsOut: type[BaseModel]  # the API's read shape of ``settings``
    # Each entry with its device and whether it is available; the view has ``available``.
    resolve: Callable[[PanelContext, Any], Any]
    # The read shape; every unavailable entry is left out unless ``admin``.
    out: Callable[[PanelContext, Any, bool], BaseModel]
    # A write's settings checked against the site, keeping entries ``old`` holds; ValueError
    # starts with the path below ``settings``.
    write: Callable[[PanelContext, Any, Any], BaseModel]
    # The switch's copy of a config panel's settings at path ``at`` (``panels.<id>``).
    copy: Callable[[PanelContext, Any, str], Copied]
    # (path below settings, device reference) pairs, for the rename warning.
    refs: Callable[[Any], list[tuple[str, str]]]
    # Mounted at /api/v1/panels/{panel_id}/<kind> behind the viewer check and panel resolution;
    # a route at "" answers at that path itself.
    router: APIRouter | None = None


class PanelContext:
    """What a kind may read of the site."""

    def __init__(
        self,
        cfg: SiteConfig,
        storage: Storage,
        registry: Registry,
        settings: DeviceSettings,
        types: dict[str, DesignationType],
        alerts: AlertConfig,
    ) -> None:
        self.cfg = cfg
        self.alerts = alerts
        self.storage = storage
        self.registry = registry
        self.settings = settings
        self.types = types

    def visible(self, dev: Device | None) -> bool:
        """In the device list and not hidden."""
        return dev is not None and dev.in_catalog and not self.settings.hidden(dev)

    def label(self, dev: Device) -> str:
        return self.settings.label(dev)

    def designation(self, dev: Device) -> Any:
        """The device's designation when its type is installed, else None."""
        d = self.settings.of(dev).designation
        return d if isinstance(d, BaseModel) else None

    def designation_type(self, d: Any) -> DesignationType:
        return self.types[d.kind]

    def stale(self, dev: Device) -> timedelta:
        return self.settings.of(dev).stale_after or self.alerts.stale_after_default or STATE_WINDOW

    def now(self) -> datetime:
        return utcnow()


@functools.cache
def installed() -> list[PanelKind]:
    return discover("sensable.panels.kinds", "KIND")


def from_context(info: ValidationInfo) -> dict[str, PanelKind]:
    """The kinds a validation was handed in its context (``kinds``), else discovery's."""
    given = (info.context or {}).get("kinds")
    return {k.kind: k for k in (installed() if given is None else given)}


def check_kind(cls: Any, v: str, info: ValidationInfo) -> str:
    """A field validator for a panel's ``kind``: one of the installed kinds."""
    kinds = from_context(info)
    if v not in kinds:
        raise unknown_kind(sorted(kinds), "panel kinds", "panel kind")
    return v


def check_settings(model: str) -> Any:
    """A field validator for a panel's ``settings``, validated with the kind's ``model``
    (``Settings`` or ``SettingsIn``) once ``kind`` has passed; left alone when it has not."""

    def check(cls: Any, v: Any, info: ValidationInfo) -> Any:
        kind = from_context(info).get(info.data.get("kind", ""))
        if kind is None:
            return v
        return getattr(kind, model).model_validate(v, from_attributes=True)

    return classmethod(check)


def context(request: Request) -> PanelContext:
    ctx: PanelContext = request.app.state.svc.panel_context
    return ctx


def this_panel(request: Request) -> Panel:
    """The panel a kind's route was reached for, resolved by the core."""
    p: Panel = request.state.panel
    return p
