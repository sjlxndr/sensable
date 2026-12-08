# SPDX-License-Identifier: Apache-2.0
"""Renaming a device from the UI (docs/adr/0016-rename-devices-from-the-zbui-ui.md).

``clean_name`` applies the name rules: Zigbee2MQTT 2.14.3's ``validateFriendlyName`` plus Sensable's
own (the ``devices.friendly_name`` column length, the depth the ``/set`` ACL grants cover, and the
topics ``Ingest.handle`` routes elsewhere or ignores). ``name_taken`` checks the name against the
catalog, and ``name_refs`` lists the config entries that refer to a device by its current name.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .catalog import ieee_of
from .config import SiteConfig
from .registry import Device, Registry
from .text import CONTROL, trim

if TYPE_CHECKING:
    from .alert_config import AlertConfig
    from .device_settings import DeviceSettings
    from .layout import Layout
    from .panels.kind import PanelKind

MAX_LENGTH = 255
MAX_SLASHES = 2

_SLASH_DIGITS = re.compile(r"/[0-9]*$")
_INGEST_SUFFIXES = ("/set", "/get", "/availability")


def clean_name(raw: str) -> str:
    """The trimmed name, or ``ValueError`` saying why it can't be a friendly name."""
    name = trim(raw)
    if not name:
        raise ValueError("name must not be empty")
    if len(name) > MAX_LENGTH:
        raise ValueError(f"name must be at most {MAX_LENGTH} characters")
    if name.startswith("/") or name.endswith("/"):
        raise ValueError("name must not start or end with '/'")
    if _SLASH_DIGITS.search(name):
        raise ValueError("name must not end with '/' followed by digits")
    if "+" in name or "#" in name:
        raise ValueError("name must not contain '+' or '#'")
    if CONTROL.search(name):
        raise ValueError("name must not contain control characters")
    if name.count("/") > MAX_SLASHES:
        raise ValueError(f"name may contain at most {MAX_SLASHES} '/'")
    if name == "bridge" or name.startswith("bridge/"):
        raise ValueError("name must not be 'bridge' or start with 'bridge/'")
    if name.endswith(_INGEST_SUFFIXES) or "/set/" in name:
        raise ValueError("name must not end with /set, /get or /availability, or contain /set/")
    return name


def name_taken(registry: Registry, dev: Device, name: str) -> bool:
    """Another catalog device has this friendly name, or any catalog device has it as its ID or
    its IEEE address."""
    return any(
        o.in_catalog
        and (name in (o.id, ieee_of(o.id)) or (o is not dev and o.friendly_name == name))
        for o in registry.by_id.values()
    )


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
