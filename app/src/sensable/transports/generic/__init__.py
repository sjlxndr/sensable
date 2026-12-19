# SPDX-License-Identifier: Apache-2.0
"""Devices that DIY gateways, ESPHome and Tasmota publish in Sensable's own JSON schema
(docs/specs/transports.md, "The generic JSON schema"; docs/transports/generic.md)."""

from __future__ import annotations

import re

from .. import Capability, Transport
from .running import Generic
from .settings import GenericSettings
from .setup import SETUP

transport = Transport(
    kind="generic",
    title="Generic MQTT",
    namespaces=("generic",),
    id_pattern=re.compile(r"[A-Za-z0-9_-]{1,48}"),
    capabilities=frozenset({Capability.commands, Capability.settings}),
    settings_model=GenericSettings,
    build=Generic,
    setup=SETUP,
)
