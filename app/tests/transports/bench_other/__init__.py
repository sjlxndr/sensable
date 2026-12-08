# SPDX-License-Identifier: Apache-2.0
"""A second throwaway transport with no optional capability, the bench transport's messages under
its own base topic, and a namespace of its own beside the one it shares with the bench."""

from __future__ import annotations

import re

from pydantic_settings import SettingsConfigDict

from sensable.transports import Capability, Transport, TransportSettings

from ..bench import Bench, provisional


class BenchOtherSettings(TransportSettings):
    model_config = SettingsConfigDict(env_prefix="SENSABLE_BENCH_OTHER_")
    url: str = "mqtt://127.0.0.1:1"
    base_topic: str = "spare"


transport = Transport(
    kind="bench_other",
    title="Bench other",
    namespaces=("spare", "shared"),
    id_pattern=re.compile(r"[a-z0-9-]{1,32}"),
    capabilities=frozenset({Capability.commands, Capability.settings}),
    settings_model=BenchOtherSettings,
    build=Bench,
    provisional=provisional,
)
