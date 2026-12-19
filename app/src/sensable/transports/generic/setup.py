# SPDX-License-Identifier: Apache-2.0
"""The generic transport's part of ``sensable setup`` (docs/specs/transports.md, "The generic
JSON schema"): the ``generic`` Mosquitto user that gateways publish as, its ACL and Sensable's,
and the overlay that publishes the broker on the network."""

from __future__ import annotations

from pathlib import Path

from .. import BASE_TOPIC, BROKER_PASSWORD_FILE, Setup, SetupEnv, SetupPart

P = "SENSABLE_GENERIC_"
OVERLAY = "compose.generic-lan.yaml"
# MQTT_BIND and MQTT_PORT are read by the overlay alone.
KEYS = frozenset(P + k for k in ("BASE_TOPIC", "MAX_DEVICES", "MQTT_BIND", "MQTT_PORT"))
FROM_DEVICES = ("state", "availability", "meta")


def plan(env: SetupEnv) -> SetupPart:
    base = env.get(P + "BASE_TOPIC", "sensable")
    if not BASE_TOPIC.fullmatch(base):
        env.error(
            f"{P}BASE_TOPIC must be /-separated levels of ASCII letters, digits, '.', '_' and '-'"
        )
    app_env = {P + "BASE_TOPIC": base, P + "PASSWORD_FILE": BROKER_PASSWORD_FILE}
    if env.get(P + "MAX_DEVICES"):
        app_env[P + "MAX_DEVICES"] = env.get(P + "MAX_DEVICES")
    published = [f"{base}/+/{kind}" for kind in FROM_DEVICES]
    acl = {
        "generic": [*(f"topic write {t}" for t in published), f"topic read {base}/+/set"],
        "sensable": [*(f"topic read {t}" for t in published), f"topic write {base}/+/set"],
    }
    if env.simulator:
        acl["simulator"] = [f"topic readwrite {base}/#"]

    def render(secrets_dir: Path) -> list[str]:
        return [
            "gateways publish generic devices as the Mosquitto user generic, whose password is "
            "in secrets/mqtt_generic.txt (docs/transports/generic.md)"
        ]

    return SetupPart(app_env=app_env, users=("generic",), acl=acl, render=render)


SETUP = Setup(keys=KEYS, plan=plan, overlay=OVERLAY)
