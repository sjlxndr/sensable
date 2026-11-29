# SPDX-License-Identifier: Apache-2.0
"""Renaming a device from the UI (docs/adr/0016-rename-devices-from-the-zbui-ui.md).

``clean_name`` applies the name rules: Zigbee2MQTT 2.14.3's ``validateFriendlyName`` plus zbui's
own (the ``devices.friendly_name`` column length, the depth the ``/set`` ACL grants cover, and the
topics ``Ingest.handle`` routes elsewhere or ignores). ``name_taken`` checks the name against the
catalog, and ``name_refs`` lists the config entries that refer to a device by its current name.
"""

from __future__ import annotations

import re

from .config import SiteConfig
from .registry import Device, Registry

MAX_LENGTH = 255
MAX_SLASHES = 2

_CONTROL = re.compile("[\x00-\x1f\x7f-\x9f\ufdd0-\ufdef\ufffe\uffff]")
_SLASH_DIGITS = re.compile(r"/[0-9]*$")
_INGEST_SUFFIXES = ("/set", "/get", "/availability")


def _trim(s: str) -> str:
    """Strip what Python's ``str.strip()`` strips plus U+FEFF, a superset of JS ``trim()``."""
    i, j = 0, len(s)
    while i < j and (s[i].isspace() or s[i] == "\ufeff"):
        i += 1
    while j > i and (s[j - 1].isspace() or s[j - 1] == "\ufeff"):
        j -= 1
    return s[i:j]


def clean_name(raw: str) -> str:
    """The trimmed name, or ``ValueError`` saying why it can't be a friendly name."""
    name = _trim(raw)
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
    if _CONTROL.search(name):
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


def name_refs(cfg: SiteConfig, dev: Device) -> list[str]:
    """Config paths naming the device by friendly name, which a rename leaves pointing nowhere."""
    name = dev.friendly_name
    if name == dev.id:
        return []
    refs = [f"devices.{name}"] if name in cfg.devices else []
    refs += [
        f"alerts.rules.{r.id}.match.device" for r in cfg.alerts.rules if r.match.device == name
    ]
    refs += [
        f"devices.{key}.panels.{p.id}.compare.device"
        for key, ov in cfg.devices.items()
        for p in ov.panels
        if p.compare is not None and p.compare.device == name
    ]
    return refs
