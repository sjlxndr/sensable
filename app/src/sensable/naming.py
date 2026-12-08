# SPDX-License-Identifier: Apache-2.0
"""The config entries that refer to a device by its current name, which a rename would leave
behind (docs/adr/0016-rename-devices-from-the-zbui-ui.md)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .config import SiteConfig
from .registry import Device

if TYPE_CHECKING:
    from .alert_config import AlertConfig
    from .device_settings import DeviceSettings
    from .layout import Layout
    from .panels.kind import PanelKind


def name_refs(
    cfg: SiteConfig,
    dev: Device,
    settings: DeviceSettings,
    layout: Layout,
    kinds: dict[str, PanelKind],
    alerts: AlertConfig,
) -> list[str]:
    """What names the device by friendly name, which a rename leaves pointing nowhere: config
    paths, and ``alert rule <name>`` for a rule in Sensable's database.

    Only what the file still sets counts: once device settings come from the database, an entry
    counts for its ``location`` while locations still come from the file, and the file's panels
    count for nothing.
    """
    name = dev.friendly_name
    ov = cfg.devices.get(name)
    in_effect = ov is not None and (
        not settings.database or (bool(ov.location) and not layout.database)
    )
    refs = [f"devices.{name}"] if in_effect else []
    if alerts.database:
        refs += [f"alert rule {r.name}" for r in alerts.rules if r.device == name]
    else:
        refs += [
            f"alerts.rules.{r.id}.match.device" for r in cfg.alerts.rules if r.match.device == name
        ]
    if not settings.database:
        for p in cfg.panels:
            refs += [
                f"panels.{p.id}.settings.{at}"
                for at, ref in kinds[p.kind].refs(p.settings)
                if ref == name
            ]
    return refs
