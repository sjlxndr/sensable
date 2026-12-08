# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's name rules for a rename (docs/adr/0016-rename-devices-from-the-zbui-ui.md).

``clean_name`` applies Zigbee2MQTT 2.14.3's ``validateFriendlyName`` plus Sensable's own rules (the
``devices.friendly_name`` column length, the depth the ``/set`` ACL grants cover, and the topics
the parser routes elsewhere or ignores). ``name_taken`` checks the name against the listed devices.
"""

from __future__ import annotations

import re

from ...registry import Device, Registry
from ...text import CONTROL, trim
from .catalog import ieee_of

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
