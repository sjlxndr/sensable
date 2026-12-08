# SPDX-License-Identifier: Apache-2.0
"""What the app reads to connect to Zigbee2MQTT's broker: the ``SENSABLE_MQTT_*`` keys."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

MAX_DEVICES = 500


class Zigbee2MQTTSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SENSABLE_MQTT_", extra="ignore")

    host: str = "mosquitto"
    port: int = 1883
    username: str | None = "sensable"
    password_file: Path | None = None
    base_topic: str = "zigbee2mqtt"

    @property
    def url(self) -> str:
        return f"mqtt://{self.host}:{self.port}"

    @property
    def max_devices(self) -> int:
        return MAX_DEVICES
