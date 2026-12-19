# SPDX-License-Identifier: Apache-2.0
"""The generic transport's broker on the network: compose.generic-lan.yaml, and the broker's
users and ACL on real Docker. Spec: docs/specs/transports.md, "Reaching the broker from the
network" and "The generic JSON schema"; Phase 3a criteria 22 and 49."""

from __future__ import annotations

import asyncio
import json
import os
import random
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

import aiomqtt
import pytest
from setup_root import ROOT, SIGN_IN

from sensable.setup import run
from sensable.transports.generic import transport as GENERIC

ENV = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
OVERLAY = "compose.generic-lan.yaml"


def _checkout(d: Path, env: str = "") -> Path:
    for f in ("compose.yaml", OVERLAY):
        shutil.copy2(ROOT / f, d / f)
    (d / "data").mkdir(exist_ok=True)
    (d / "data/app.env").touch()
    (d / ".env").write_text(env)
    return d


def _config(d: Path, *files: str) -> subprocess.CompletedProcess[str]:
    args = [a for f in files for a in ("-f", f)]
    return subprocess.run(
        ["docker", "compose", *args, "--profile", "*", "config", "--format", "json"],
        cwd=d,
        env=ENV,
        capture_output=True,
        text=True,
        check=False,
    )


def _services(d: Path, *files: str) -> dict:
    r = _config(d, *files)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)["services"]


# ---------------------------------------------------------------- docker compose config


def test_the_overlay_publishes_the_broker_on_the_bind_and_port(tmp_path: Path) -> None:
    d = _checkout(
        tmp_path, "SENSABLE_GENERIC_MQTT_BIND=192.0.2.10\nSENSABLE_GENERIC_MQTT_PORT=11883\n"
    )
    services = _services(d, "compose.yaml", OVERLAY)
    (port,) = services["mosquitto"]["ports"]
    assert port["host_ip"] == "192.0.2.10" and port["published"] == "11883"
    assert port["target"] == 1883
    assert set(services["mosquitto"]["networks"]) == {"mqtt", "mqtt-lan"}
    joined = sorted(n for n, s in services.items() if "mqtt-lan" in (s.get("networks") or {}))
    assert joined == ["mosquitto"]


def test_the_port_defaults_to_1883(tmp_path: Path) -> None:
    d = _checkout(tmp_path, "SENSABLE_GENERIC_MQTT_BIND=192.0.2.10\n")
    (port,) = _services(d, "compose.yaml", OVERLAY)["mosquitto"]["ports"]
    assert port["published"] == "1883"


def test_the_overlay_fails_with_the_bind_unset(tmp_path: Path) -> None:
    r = _config(_checkout(tmp_path), "compose.yaml", OVERLAY)
    assert r.returncode != 0
    assert "SENSABLE_GENERIC_MQTT_BIND" in r.stderr


def test_without_the_overlay_the_broker_publishes_no_port(tmp_path: Path) -> None:
    services = _services(_checkout(tmp_path), "compose.yaml")
    assert not services["mosquitto"].get("ports")
    assert set(services["mosquitto"]["networks"]) == {"mqtt"}


@pytest.mark.parametrize(
    ("env", "base"), [("", "sensable"), ("SENSABLE_GENERIC_BASE_TOPIC=diy\n", "diy")]
)
def test_the_simulator_gets_the_generic_base_topic(tmp_path: Path, env: str, base: str) -> None:
    sim = _services(_checkout(tmp_path, env), "compose.yaml")["simulator"]
    assert sim["environment"]["SENSABLE_SIM_GENERIC_BASE_TOPIC"] == base


# ---------------------------------------------------------------- the broker on real Docker


def _free_port() -> int:
    for _ in range(50):
        port = random.randint(55400, 55999)  # noqa: S311 - a port, not a secret
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise AssertionError("no free port above 55400")


@pytest.fixture(scope="module")
def broker(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """Mosquitto from compose.yaml and the overlay, as a throwaway project, with the users and
    ACL setup writes for the generic transport and the dev profile."""
    port = _free_port()
    d = tmp_path_factory.mktemp("generic-lan")
    (d / "config").mkdir()
    shutil.copy(ROOT / "config/sensable.example.yaml", d / "config/sensable.yaml")
    for rel in ("deploy/mosquitto/mosquitto.conf", "deploy/ingress/nginx.conf.template"):
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, d / rel)
    _checkout(
        d,
        SIGN_IN
        + "COMPOSE_PROFILES=dev\nSENSABLE_TRANSPORTS=generic\n"
        + f"COMPOSE_FILE=compose.yaml:{OVERLAY}\n"
        + f"SENSABLE_GENERIC_MQTT_BIND=127.0.0.1\nSENSABLE_GENERIC_MQTT_PORT={port}\n",
    )
    assert run(d, transports=[GENERIC]) == 0
    (d / "data/mosquitto/data").mkdir(parents=True, exist_ok=True)
    project = f"sensable-ci-generic-{uuid.uuid4().hex[:8]}"
    env = {**ENV, "SENSABLE_UID": str(os.getuid()), "SENSABLE_GID": str(os.getgid())}
    compose = ["docker", "compose", "-p", project]
    try:
        subprocess.run(
            [*compose, "up", "-d", "--no-deps", "mosquitto"],
            cwd=d,
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        secrets = d / "secrets"
        passwords = {
            "generic": (secrets / "mqtt_generic.txt").read_text().strip(),
            "sensable": (secrets / "transports/mosquitto.txt").read_text().strip(),
            "simulator": (secrets / "mqtt_simulator.txt").read_text().strip(),
        }
        deadline = time.monotonic() + 30
        while True:
            try:
                asyncio.run(_connect(port, "generic", passwords["generic"]))
                break
            except aiomqtt.MqttError:
                assert time.monotonic() < deadline, "the broker never took the generic user"
                time.sleep(0.5)
        yield port, passwords
    finally:
        subprocess.run(
            [*compose, "down", "-v", "--remove-orphans"], cwd=d, env=env, capture_output=True
        )


async def _connect(port: int, user: str | None, password: str | None) -> None:
    async with aiomqtt.Client("127.0.0.1", port, username=user, password=password):
        pass


def test_the_generic_user_connects_on_the_published_port(broker) -> None:  # type: ignore[no-untyped-def]
    port, passwords = broker
    asyncio.run(_connect(port, "generic", passwords["generic"]))


def test_an_anonymous_connection_is_refused(broker) -> None:  # type: ignore[no-untyped-def]
    port, _ = broker
    with pytest.raises(aiomqtt.MqttError):
        asyncio.run(_connect(port, None, None))


def test_a_wrong_password_is_refused(broker) -> None:  # type: ignore[no-untyped-def]
    port, _ = broker
    with pytest.raises(aiomqtt.MqttError):
        asyncio.run(_connect(port, "generic", "not-the-password"))


def test_the_acl_holds_generic_and_sensable_to_their_topics(broker) -> None:  # type: ignore[no-untyped-def]
    """Criterion 22. MQTT 3.1.1 gives the publisher no error, so a reader allowed every topic
    under the base (the simulator, with dev on) shows what the broker let through; one allowed
    publish by each user proves the reader is listening."""
    port, passwords = broker
    base = "sensable/acl-probe"
    sends = [
        ("generic", f"{base}/set"),
        ("generic", f"{base}/state"),
        ("sensable", f"{base}/state"),
        ("sensable", f"{base}/meta"),
        ("sensable", f"{base}/set"),
    ]

    async def go() -> list[tuple[str, str]]:
        got: list[tuple[str, str]] = []
        async with aiomqtt.Client(
            "127.0.0.1", port, username="simulator", password=passwords["simulator"]
        ) as reader:
            await reader.subscribe(f"{base}/#", qos=1)
            for user, topic in sends:
                async with aiomqtt.Client(
                    "127.0.0.1", port, username=user, password=passwords[user]
                ) as c:
                    await c.publish(topic, user, qos=1)

            async def read() -> None:
                async for m in reader.messages:
                    got.append((bytes(m.payload).decode(), str(m.topic)))  # type: ignore[arg-type]

            try:
                async with asyncio.timeout(2):
                    await read()
            except TimeoutError:
                pass
        return got

    assert sorted(asyncio.run(go())) == [
        ("generic", f"{base}/state"),
        ("sensable", f"{base}/set"),
    ]
