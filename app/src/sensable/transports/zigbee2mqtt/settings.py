# SPDX-License-Identifier: Apache-2.0
"""What the app reads to connect to Zigbee2MQTT's broker: the ``SENSABLE_ZIGBEE2MQTT_*`` keys."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Zigbee2MQTTSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SENSABLE_ZIGBEE2MQTT_", extra="ignore")

    mqtt_url: str = "mqtt://mosquitto:1883"
    username: str | None = "sensable"
    password_file: Path | None = None
    base_topic: str = "zigbee2mqtt"
    max_devices: int = Field(default=500, ge=1)

    @property
    def url(self) -> str:
        return self.mqtt_url
