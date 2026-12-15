# SPDX-License-Identifier: Apache-2.0
"""The database password and Pomerium's secrets reach their containers as files, so neither
`docker compose config` nor `docker inspect` shows them. Spec: docs/specs/secrets-as-files.md,
criteria 5, 6 and 7."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import uuid
from pathlib import Path

import pytest
import yaml
from setup_root import SIGN_IN, setup_root

ROOT = Path(__file__).resolve().parents[2]
ENV = {"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]}
POMERIUM_SECRETS = {
    "pomerium_shared_secret": "SHARED_SECRET_FILE",
    "pomerium_cookie_secret": "COOKIE_SECRET_FILE",
    "pomerium_idp_client_secret": "IDP_CLIENT_SECRET_FILE",
}


def _compose(d: Path, *args: str, env: dict[str, str] = ENV) -> str:
    return subprocess.run(
        ["docker", "compose", *args], cwd=d, env=env, capture_output=True, text=True, check=True
    ).stdout


@pytest.fixture(scope="module")
def services(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """`docker compose config` of compose.yaml with every profile enabled."""
    d = tmp_path_factory.mktemp("compose")
    shutil.copy2(ROOT / "compose.yaml", d / "compose.yaml")
    (d / "data").mkdir()
    (d / "data/app.env").touch()
    (d / "data/pomerium.env").write_text("SENSABLE_INPUTS_SHA256=from-data\n")
    return json.loads(_compose(d, "--profile", "*", "config", "--format", "json"))["services"]


def test_pomerium_reads_its_secrets_from_files(services: dict) -> None:
    pom = services["pomerium"]
    assert sorted(s["source"] for s in pom["secrets"]) == sorted(POMERIUM_SECRETS)
    for name, var in POMERIUM_SECRETS.items():
        assert pom["environment"][var] == f"/run/secrets/{name}"
    assert not {"SHARED_SECRET", "COOKIE_SECRET", "IDP_CLIENT_SECRET"} & pom["environment"].keys()
    # `config` folds an env_file into the environment: this value is data/pomerium.env's.
    assert pom["environment"]["SENSABLE_INPUTS_SHA256"] == "from-data"


def test_pomeriums_env_file_is_optional() -> None:
    # The property is the file's own declaration: `config` drops an env_file it folded in.
    pom = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]["pomerium"]
    assert pom["env_file"] == [{"path": "./data/pomerium.env", "required": False}]


@pytest.mark.parametrize("color", ["app-blue", "app-green"])
def test_the_app_reads_the_password_file(services: dict, color: str) -> None:
    app = services[color]
    assert sorted(s["source"] for s in app["secrets"]) == ["pgpass", "vapid_private"]
    assert app["environment"]["PGPASSFILE"] == "/run/secrets/pgpass"


def test_compose_config_shows_no_secret(tmp_path: Path) -> None:
    env = SIGN_IN + "COMPOSE_PROFILES=timescale\n"
    d = setup_root(tmp_path, env)
    sec = d / "secrets"
    values = [(sec / name).read_text().strip() for name in POMERIUM_SECRETS]
    values.append((sec / "postgres_password.txt").read_text().strip())
    assert all(len(v) >= 16 for v in values), "setup generated every secret"
    out = _compose(d, "--profile", "*", "config")
    for v in values:
        assert v not in out


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def test_a_new_hash_recreates_pomerium(tmp_path: Path) -> None:
    # `up -d` does not see a secret file's content, only data/pomerium.env's, which setup
    # derives from it. Run on real Docker as a throwaway project, on loopback ports of its own.
    d = tmp_path
    shutil.copy2(ROOT / "compose.yaml", d / "compose.yaml")
    (d / "data").mkdir()
    (d / "secrets").mkdir()
    for name in POMERIUM_SECRETS:
        (d / "secrets" / name).write_text("a")
        (d / "secrets" / name).chmod(0o600)
    hashes = d / "data/pomerium.env"
    hashes.write_text("SENSABLE_INPUTS_SHA256=1\n")
    project = ["-p", f"sensable-gate-{uuid.uuid4().hex[:8]}"]
    env = {
        **ENV,
        "SENSABLE_UID": str(os.getuid()),
        "SENSABLE_GID": str(os.getgid()),
        "SENSABLE_HTTPS_BIND": "127.0.0.1",
        "SENSABLE_HTTP_BIND": "127.0.0.1",
        "SENSABLE_HTTPS_PORT": str(_free_port()),
        "SENSABLE_HTTP_PORT": str(_free_port()),
    }

    def up() -> str:
        _compose(d, *project, "up", "-d", "--no-deps", "pomerium", env=env)
        return _compose(d, *project, "ps", "-a", "-q", "pomerium", env=env).strip()

    try:
        first = up()
        (d / "secrets/pomerium_idp_client_secret").write_text("b")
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
