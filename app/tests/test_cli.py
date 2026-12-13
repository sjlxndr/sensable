# SPDX-License-Identifier: Apache-2.0
"""The `./sensable` wrapper's preflight checks, run against a stub `docker` on PATH."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from .conftest import REPO

# `docker compose version --short` output: Compose prints the bare version, and distribution
# builds append their own suffix.
STUB = """#!/bin/sh
if [ "$*" = "compose version --short" ] || [ "$*" = "compose version" ]; then
  [ -n "$FAKE_COMPOSE" ] || { echo "docker: unknown command: docker compose" >&2; exit 1; }
  echo "$FAKE_COMPOSE"
  exit 0
fi
exit 0
"""


def sensable_help(tmp_path: Path, compose: str) -> subprocess.CompletedProcess[str]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB)
    docker.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE_COMPOSE": compose}
    return subprocess.run(  # noqa: S603 - the repo's own script, fixed arguments
        [str(REPO / "sensable"), "help"], env=env, capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("version", ["2.24.0", "2.40.3+ds1-0ubuntu1", "2.24.0-desktop.1", "3.0.0"])
def test_compose_2_24_or_later_runs(tmp_path: Path, version: str) -> None:
    r = sensable_help(tmp_path, version)
    assert r.returncode == 0, r.stderr
    assert r.stdout.startswith("Usage: ./sensable")


@pytest.mark.parametrize("version", ["2.23.3", "2.3.0", "1.29.2"])
def test_older_compose_is_refused_naming_2_24(tmp_path: Path, version: str) -> None:
    r = sensable_help(tmp_path, version)
    assert r.returncode == 1
    assert "2.24" in r.stderr and version in r.stderr
    assert r.stdout == ""


def test_missing_compose_is_refused_naming_2_24(tmp_path: Path) -> None:
    r = sensable_help(tmp_path, "")
    assert r.returncode == 1
    assert "2.24" in r.stderr


# ---------------------------------------------------------------- docs/specs/transports.md, Phase 2c
RECORDING = """#!/bin/sh
echo "$*" >> "$DOCKER_LOG"
# What a client reads its options from (docs/specs/hardening-items.md, criterion 4).
case "$*" in *mosquitto_pub*) cat > "$DOCKER_STDIN" ;; esac
if [ "$*" = "compose version --short" ]; then echo 2.40.0; fi
exit 0
"""


def _checkout(tmp_path: Path, env: str) -> Path:
    root = tmp_path / "checkout"
    (root / "config").mkdir(parents=True)
    shutil.copy(REPO / "sensable", root / "sensable")
    (root / "config" / "sensable.yaml").write_text("site: {}\n")
    (root / ".env").write_text(env)
    return root


def _sensable(
    tmp_path: Path, root: Path, *args: str, **extra: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    docker = bin_dir / "docker"
    docker.write_text(RECORDING)
    docker.chmod(0o755)
    log = tmp_path / "docker.log"
    log.write_text("")
    env = {
        "PATH": f"{bin_dir}:/usr/bin:/bin",
        "HOME": str(tmp_path),
        "DOCKER_LOG": str(log),
        "DOCKER_STDIN": str(tmp_path / "docker.stdin"),
        **extra,
    }
    r = subprocess.run(  # noqa: S603 - the repo's own script, fixed arguments
        [str(root / "sensable"), *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return r, log.read_text().splitlines()


@pytest.mark.parametrize("quote", ["", "'", '"'])
@pytest.mark.parametrize("command", ["setup", "check"])
def test_setup_and_check_run_the_image_dotenv_names(
    tmp_path: Path, command: str, quote: str
) -> None:
    # A trailing comment only after an unquoted value, the subset setup's parse_env reads.
    comment = "" if quote else " # pinned"
    env = f"SENSABLE_IMAGE={quote}example/app{quote}\nSENSABLE_VERSION={quote}1.2{quote}{comment}\n"
    root = _checkout(tmp_path, env)
    r, calls = _sensable(tmp_path, root, command)
    assert r.returncode == 0, r.stderr
    (run,) = [c for c in calls if c.startswith("run ")]
    assert "example/app:1.2 setup --root /work" in run
    if command == "check":
        assert run.endswith("setup --root /work --check")
        assert f"-v {root}:/work:ro" in run
        assert not (root / "data").exists() and not (root / "secrets").exists()


def test_the_environment_wins_over_dotenv(tmp_path: Path) -> None:
    root = _checkout(tmp_path, "SENSABLE_IMAGE=example/app\nSENSABLE_VERSION=1.2\n")
    r, calls = _sensable(tmp_path, root, "setup", SENSABLE_VERSION="2.0")
    assert r.returncode == 0, r.stderr
    (run,) = [c for c in calls if c.startswith("run ")]
    assert "example/app:2.0 setup" in run


def test_without_either_it_runs_sensable_local(tmp_path: Path) -> None:
    root = _checkout(tmp_path, "SENSABLE_TLS=local\n")
    r, calls = _sensable(tmp_path, root, "check")
    assert r.returncode == 0, r.stderr
    (run,) = [c for c in calls if c.startswith("run ")]
    assert "sensable:local setup --root /work --check" in run


def _app_env(root: Path, transports: str, base: str | None = None) -> None:
    (root / "data").mkdir()
    body = f"SENSABLE_TRANSPORTS='{transports}'\n"
    if base is not None:
        body += f"SENSABLE_ZIGBEE2MQTT_BASE_TOPIC='{base}'\n"
    (root / "data" / "app.env").write_text(body)
    (root / "secrets").mkdir()
    (root / "secrets" / "mqtt_zigbee2mqtt.txt").write_text("pw\n")


def test_pair_publishes_under_the_base_topic_setup_wrote(tmp_path: Path) -> None:
    root = _checkout(tmp_path, "SENSABLE_ZIGBEE2MQTT_BASE_TOPIC=zb\n")
    _app_env(root, '["zigbee2mqtt"]', "zb")
    r, calls = _sensable(tmp_path, root, "pair", "60")
    assert r.returncode == 0, r.stderr
    (pub,) = [c for c in calls if "mosquitto_pub" in c]
    # The password reaches the client on stdin, never in an argv `ps` shows.
    assert "-o /dev/stdin" in pub and "-P" not in pub.split() and "pw" not in pub.split()
    assert (tmp_path / "docker.stdin").read_text() == "-u zigbee2mqtt\n-P pw\n"
    assert '-t zb/bridge/request/permit_join -m {"time": 60}' in pub


def test_pair_refuses_without_setup_or_the_transport(tmp_path: Path) -> None:
    root = _checkout(tmp_path, "")
    r, calls = _sensable(tmp_path, root, "pair")
    assert r.returncode == 1 and "./sensable setup" in r.stderr
    assert not [c for c in calls if "mosquitto_pub" in c]

    _app_env(root, '["other"]')
    r, calls = _sensable(tmp_path, root, "pair")
    assert r.returncode == 1 and "zigbee2mqtt" in r.stderr
    assert not [c for c in calls if "mosquitto_pub" in c]

    (root / "data" / "app.env").write_text("SENSABLE_TRANSPORTS='[\"zigbee2mqtt\"]'\n")
    r, calls = _sensable(tmp_path, root, "pair")
    assert r.returncode == 1 and "./sensable setup" in r.stderr
    assert not [c for c in calls if "mosquitto_pub" in c]


def test_check_config_is_no_longer_a_command() -> None:
    from sensable.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["check-config"])
    assert exc.value.code == 2
