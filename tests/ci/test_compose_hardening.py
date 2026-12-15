# SPDX-License-Identifier: Apache-2.0
"""The tunnel token reaches cloudflared as a file and a new one recreates it, and the broker's
healthcheck keeps its password off the command line. Spec: docs/specs/hardening-items.md,
In scope items 3 and 4."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from images import compose_image

ROOT = Path(__file__).resolve().parents[2]
ENV = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}


def _checkout(d: Path) -> Path:
    shutil.copy2(ROOT / "compose.yaml", d / "compose.yaml")
    for stub in ("data/app.env",):
        (d / stub).parent.mkdir(parents=True, exist_ok=True)
        (d / stub).touch()
    (d / "secrets").mkdir()
    (d / ".env").write_text("")
    return d


def _compose(d: Path, *args: str) -> str:
    return subprocess.run(
        ["docker", "compose", *args], cwd=d, env=ENV, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture(scope="module")
def services(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """`docker compose config` of compose.yaml with every profile enabled."""
    d = _checkout(tmp_path_factory.mktemp("compose"))
    return json.loads(_compose(d, "--profile", "*", "config", "--format", "json"))["services"]


def test_cloudflared_reads_the_token_from_a_secret_file(services: dict) -> None:
    cf = services["cloudflared"]
    env = cf.get("environment") or {}
    assert env.get("TUNNEL_TOKEN_FILE") == "/run/secrets/cloudflare_tunnel_token"
    assert "TUNNEL_TOKEN" not in env
    assert [s["source"] for s in cf["secrets"]] == ["cloudflare_tunnel_token"]


def test_a_new_token_hash_recreates_cloudflared(tmp_path: Path) -> None:
    # `up -d` does not see a secret file's content, only data/cloudflared.env's, which setup
    # derives from it. Run on real Docker as a throwaway project.
    d = _checkout(tmp_path)
    token = d / "secrets/cloudflare_tunnel_token.txt"
    token.write_text("a")
    token.chmod(0o600)
    hashes = d / "data/cloudflared.env"
    hashes.write_text("SENSABLE_INPUTS_SHA256=1\n")
    project = ["-p", f"sensable-gate-{uuid.uuid4().hex[:8]}", "--profile", "tunnel"]
    env = {**ENV, "SENSABLE_UID": str(os.getuid()), "SENSABLE_GID": str(os.getgid())}

    def up() -> str:
        subprocess.run(
            ["docker", "compose", *project, "up", "-d", "--no-deps", "cloudflared"],
            cwd=d,
            env=env,
            capture_output=True,
            check=True,
        )
        return _compose(d, *project, "ps", "-a", "-q", "cloudflared").strip()

    try:
        first = up()
        token.write_text("b")
        assert up() == first, "a secret file's content alone does not recreate it"
        hashes.write_text("SENSABLE_INPUTS_SHA256=2\n")
        assert up() != first
    finally:
        subprocess.run(
            ["docker", "compose", *project, "down", "--remove-orphans"],
            cwd=d,
            env=env,
            capture_output=True,
            check=False,
        )


def test_the_pinned_cloudflared_reads_the_token_file(tmp_path: Path) -> None:
    token = tmp_path / "token"
    token.write_text("not-a-token")
    token.chmod(0o644)
    r = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--name",
            f"sensable-probe-{uuid.uuid4().hex[:8]}",
            "-v",
            f"{token}:/run/secrets/cloudflare_tunnel_token:ro",
            "-e",
            "TUNNEL_TOKEN_FILE=/run/secrets/cloudflare_tunnel_token",
            compose_image("cloudflared"),
            "tunnel",
            "--no-autoupdate",
            "run",
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert "Provided Tunnel token is not valid" in r.stdout + r.stderr, r.stdout + r.stderr


def test_the_broker_healthcheck_keeps_its_password_off_the_command_line(services: dict) -> None:
    kind, command = services["mosquitto"]["healthcheck"]["test"]
    assert kind == "CMD-SHELL"
    command = command.replace("$$", "$")
    options, client = command.split("|", 1)
    # printf turns the \n into newlines; the -P lives only in its format, never in an argv.
    assert options.startswith("printf -- '-u healthcheck\\n-P %s\\n' ")
    assert "-o /dev/stdin" in client and "-P" not in client.split()

    name = f"sensable-probe-{uuid.uuid4().hex[:8]}"
    broker = (
        "printf 'listener 1883 127.0.0.1\\nallow_anonymous false\\npassword_file /tmp/pw\\n'"
        " > /tmp/m.conf && mosquitto_passwd -b -c /tmp/pw healthcheck right"
        " && chown mosquitto:mosquitto /tmp/pw && chmod 600 /tmp/pw"
        " && mkdir -p /run/secrets && exec mosquitto -c /tmp/m.conf"
    )
    image = compose_image("mosquitto")
    subprocess.run(
        ["docker", "run", "-d", "--name", name, "--entrypoint", "sh", image, "-c", broker],
        capture_output=True,
        check=True,
    )
    try:

        def check(password: str) -> int:
            secret = f"printf '%s\\n' {password} > /run/secrets/mqtt_healthcheck"
            subprocess.run(["docker", "exec", name, "sh", "-c", secret], check=True)
            return subprocess.run(
                ["docker", "exec", name, "sh", "-c", command], capture_output=True, check=False
            ).returncode

        deadline = time.monotonic() + 20
        while check("right") != 0:
            assert time.monotonic() < deadline, "the healthcheck never passed"
            time.sleep(0.5)
        assert check("wrong") != 0
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
