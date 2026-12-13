# SPDX-License-Identifier: Apache-2.0
"""Zigbee2MQTT's part of ``sensable setup`` (docs/specs/transports.md, Phase 2c): its Mosquitto
user and ACL, its admin-only route, its certificate name, and ``data/z2m/``."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import Any

import yaml

from ...setup import secret, write
from .. import Route, Setup, SetupEnv, SetupPart

P = "SENSABLE_ZIGBEE2MQTT_"
ADAPTERS = {"ember", "zstack", "deconz", "zigate", "zboss", "ezsp", "zoh"}
# Where the app container sees the password setup generates for the user ``sensable``.
PASSWORD_FILE = "/run/secrets/transports/mosquitto.txt"  # noqa: S105 - a path, not a password
# The base topic goes into the broker's ACL lines, so nothing that would widen them: no MQTT
# wildcard, no $-topic, no empty level, no whitespace (docs/specs/hardening-items.md).
BASE_TOPIC = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
KEYS = frozenset(
    P + k
    for k in (
        "BASE_TOPIC",
        "MAX_DEVICES",
        "ADAPTER",
        "SERIAL_PORT",
        "BAUDRATE",
        "RTSCTS",
        "CHANNEL",
        "PROXY_ROUTE",
        "DOMAIN",
        "SERIAL_GID",
        "FRONTEND_BIND",
        "FRONTEND_PORT",
    )
)


def plan(env: SetupEnv) -> SetupPart:
    base = env.get(P + "BASE_TOPIC", "zigbee2mqtt")
    if not BASE_TOPIC.fullmatch(base):
        env.error(
            f"{P}BASE_TOPIC must be /-separated levels of ASCII letters, digits, '.', '_' and '-'"
        )
    adapter = env.get(P + "ADAPTER", "ember")
    if adapter not in ADAPTERS:
        env.error(f"{P}ADAPTER must be one of {sorted(ADAPTERS)}")
    try:
        channel = int(env.get(P + "CHANNEL", "25"))
        if not 11 <= channel <= 26:
            raise ValueError
    except ValueError:
        env.error(f"{P}CHANNEL must be 11-26")
        channel = 25
    try:
        baudrate = int(env.get(P + "BAUDRATE", "115200"))
    except ValueError:
        env.error(f"{P}BAUDRATE must be a number")
        baudrate = 115200
    rtscts = env.flag(P + "RTSCTS")
    app_env = {P + "BASE_TOPIC": base, P + "PASSWORD_FILE": PASSWORD_FILE}
    if env.get(P + "MAX_DEVICES"):
        app_env[P + "MAX_DEVICES"] = env.get(P + "MAX_DEVICES")
    acl = {
        "zigbee2mqtt": [f"topic readwrite {base}/#"],
        "sensable": [
            f"topic read {base}/#",
            # Commands only; device names may contain up to two '/'.
            f"topic write {base}/+/set",
            f"topic write {base}/+/+/set",
            f"topic write {base}/+/+/+/set",
            # Bridge requests Sensable sends, and no others (ADR-0015, ADR-0016, ADR-0022,
            # ADR-0031).
            f"topic write {base}/bridge/request/permit_join",
            f"topic write {base}/bridge/request/device/remove",
            f"topic write {base}/bridge/request/device/rename",
            f"topic write {base}/bridge/request/device/interview",
            f"topic write {base}/bridge/request/device/configure",
            f"topic write {base}/bridge/request/device/ota_update/check",
            f"topic write {base}/bridge/request/device/ota_update/update",
        ],
    }
    if env.simulator:
        acl["simulator"] = [f"topic readwrite {base}/#"]
    domain = env.get(P + "DOMAIN", f"z2m.{env.domain}")
    routes = (
        [Route(domain, "http://zigbee2mqtt:8080", websockets=True)]
        if env.flag(P + "PROXY_ROUTE")
        else []
    )

    def render(secrets_dir: Path) -> list[str]:
        return _render(
            env.root / "data" / "z2m", secrets_dir, base, adapter, baudrate, rtscts, channel
        )

    return SetupPart(
        app_env=app_env,
        users=("zigbee2mqtt",),
        acl=acl,
        routes=routes,
        names=[domain],
        render=render,
    )


def _render(
    z: Path, sec: Path, base: str, adapter: str, baudrate: int, rtscts: bool, channel: int
) -> list[str]:
    notes: list[str] = []
    secret_file = z / "secret.yaml"
    existing = yaml.safe_load(secret_file.read_text()) if secret_file.exists() else {}
    secret_vals = {
        "mqtt_password": secret(sec / "mqtt_zigbee2mqtt.txt"),
        "frontend_auth_token": existing.get("frontend_auth_token") or secrets.token_urlsafe(24),
        # GENERATE on first start; Z2M then writes the real key back into this file.
        "network_key": existing.get("network_key", "GENERATE"),
    }
    write(secret_file, yaml.safe_dump(secret_vals, sort_keys=False), 0o600)
    cfg_file = z / "configuration.yaml"
    if cfg_file.exists():
        cur = yaml.safe_load(cfg_file.read_text()) or {}
        ch = (cur.get("advanced") or {}).get("channel")
        if ch is not None and ch != channel:
            notes.append(
                f"Zigbee channel in data/z2m/configuration.yaml is {ch}, .env says {channel}. "
                "Not changed: changing the channel of a formed network means re-pairing devices. "
                "Edit the file yourself if you really mean it."
            )
        return notes
    conf: dict[str, Any] = {
        "version": 5,
        "homeassistant": {"enabled": False},
        "mqtt": {
            "server": "mqtt://mosquitto:1883",
            "base_topic": base,
            "user": "zigbee2mqtt",
            "password": "!secret mqtt_password",
            "client_id": "zigbee2mqtt",
        },
        "serial": {
            "port": "/dev/zigbee",
            "adapter": adapter,
            "baudrate": baudrate,
            "rtscts": rtscts,
        },
        "advanced": {
            "channel": channel,
            "network_key": "!secret network_key",
            "pan_id": "GENERATE",
            "ext_pan_id": "GENERATE",
            "log_level": "info",
            "log_output": ["console"],
            "last_seen": "ISO_8601",
            "enable_external_js": False,
        },
        "availability": {"enabled": True},
        "frontend": {
            "enabled": True,
            "port": 8080,
            "host": "0.0.0.0",  # noqa: S104 - container side; host bind is set in compose
            "auth_token": "!secret frontend_auth_token",
        },
    }
    header = (
        "# Zigbee2MQTT configuration, created once by `sensable setup`.\n"
        "# Zigbee2MQTT edits this file itself; it is yours now. Secrets live in secret.yaml.\n"
        "# Docs: https://www.zigbee2mqtt.io/guide/configuration/\n"
    )
    write(cfg_file, header + yaml.safe_dump(conf, sort_keys=False), 0o600)
    notes.append(f"created data/z2m/configuration.yaml (channel {channel}, adapter {adapter})")
    return notes


SETUP = Setup(keys=KEYS, plan=plan, profile="zigbee")
