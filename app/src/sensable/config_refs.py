# SPDX-License-Identifier: Apache-2.0
"""Device references in config/sensable.yaml that name no device (docs/specs/transports.md,
Phase 1). A reference resolves as a device ID first, then as the friendly name of exactly one
device."""

from __future__ import annotations

import logging
from collections.abc import Mapping

from .config import SiteConfig
from .panels.kind import PanelKind
from .registry import Registry

log = logging.getLogger(__name__)


def unresolved(
    cfg: SiteConfig,
    registry: Registry,
    kinds: Mapping[str, PanelKind],
    *,
    settings_from_file: bool,
    locations_from_file: bool,
    alerts_from_file: bool,
) -> list[str]:
    """The path of each reference, in a section the file still sets, that resolves to no device;
    one naming a friendly name two devices share is marked ambiguous."""
    out: list[str] = []

    def check(path: str, ref: str) -> None:
        if ref in registry.by_id:
            return
        dev = registry.by_name.get(ref)
        if dev is None:
            out.append(path)
        elif dev.name_shared:
            out.append(f"{path} (ambiguous)")

    for key, ov in cfg.devices.items():
        if settings_from_file or (ov.location and locations_from_file):
            check(f"devices.{key}", key)
    if settings_from_file:
        for p in cfg.panels:
            for at, ref in kinds[p.kind].refs(p.settings):
                check(f"panels.{p.id}.settings.{at}", ref)
    if alerts_from_file:
        for r in cfg.alerts.rules:
            if r.match.device:
                check(f"alerts.rules.{r.id}.match.device", r.match.device)
    return out


def log_unresolved(refs: list[str]) -> None:
    if refs:
        log.warning(
            "device references in config/sensable.yaml that resolve to no device, or to a name "
            "two devices share; write each as its device ID, as its device page shows it: %s",
            ", ".join(refs),
        )
