# SPDX-License-Identifier: Apache-2.0
"""Zigbee devices, through Zigbee2MQTT (docs/specs/transports.md)."""

from __future__ import annotations

import re

from .. import Capability, Transport
from .bridge import KIND, Zigbee2MQTT
from .catalog import is_placeholder
from .router import router
from .settings import Zigbee2MQTTSettings
from .setup import SETUP

transport = Transport(
    kind=KIND,
    title="Zigbee2MQTT",
    namespaces=("zigbee",),
    id_pattern=re.compile(r"0x[0-9a-f]{16}|unknown-[0-9a-f]{16}"),
    capabilities=frozenset(Capability),
    settings_model=Zigbee2MQTTSettings,
    build=Zigbee2MQTT,
    provisional=is_placeholder,
    router=router,
    setup=SETUP,
)
