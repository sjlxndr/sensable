# SPDX-License-Identifier: Apache-2.0
"""Renaming a device from the UI (docs/adr/0016-rename-devices-from-the-zbui-ui.md).

``clean_name`` applies the name rules: Zigbee2MQTT 2.14.3's ``validateFriendlyName`` plus zbui's
own (the ``devices.friendly_name`` column length, the depth the ``/set`` ACL grants cover, and the
topics ``Ingest.handle`` routes elsewhere or ignores). ``name_taken`` checks the name against the
catalog, and ``name_refs`` lists the config entries that refer to a device by its current name.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .config import SiteConfig
from .registry import Device, Registry

if TYPE_CHECKING:
    from .device_settings import DeviceSettings
    from .layout import Layout

MAX_LENGTH = 255
MAX_SLASHES = 2

CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ufdd0-\ufdef\ufffe\uffff]")
_SLASH_DIGITS = re.compile(r"/[0-9]*$")
_INGEST_SUFFIXES = ("/set", "/get", "/availability")


def trim(s: str) -> str:
    """Strip what Python's ``str.strip()`` strips plus U+FEFF, a superset of JS ``trim()``."""
    i, j = 0, len(s)
    while i < j and (s[i].isspace() or s[i] == "\ufeff"):
        i += 1
    while j > i and (s[j - 1].isspace() or s[j - 1] == "\ufeff"):
        j -= 1
    return s[i:j]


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
    """Another catalog device has this friendly name, or any catalog device has it as its id."""
    return any(
        o.in_catalog and (o.id == name or (o is not dev and o.friendly_name == name))
        for o in registry.by_id.values()
    )


def name_refs(cfg: SiteConfig, dev: Device, settings: DeviceSettings, layout: Layout) -> list[str]:
    """Config paths naming the device by friendly name, which a rename leaves pointing nowhere.

    Only what the file still sets counts: once device settings come from the database, an entry
    counts for its ``label``, or its ``location`` while locations still come from the file, and
    the file's panels count for nothing.
    """
    name = dev.friendly_name
    if name == dev.id:
        return []
    ov = cfg.devices.get(name)
    in_effect = ov is not None and (
        not settings.database or bool(ov.label) or (bool(ov.location) and not layout.database)
    )
    refs = [f"devices.{name}"] if in_effect else []
    refs += [
        f"alerts.rules.{r.id}.match.device" for r in cfg.alerts.rules if r.match.device == name
    ]
    if not settings.database:
        for p in cfg.panels:
            if p.settings.device == name:
                refs.append(f"panels.{p.id}.settings.device")
            if p.settings.compare is not None and p.settings.compare.device == name:
                refs.append(f"panels.{p.id}.settings.compare.device")
    return refs
