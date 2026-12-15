# SPDX-License-Identifier: Apache-2.0
"""The app's storage connects to the pinned TimescaleDB image with the URL and password file
setup writes, and fails to without the file. Spec: docs/specs/secrets-as-files.md, criterion 9.

The test connects from the host, so the URL and the password file both name a loopback port
where the stack names `timescale:5432`; the format, the escaping and the file's mode are
setup's."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from images import compose_image
from setup_root import SIGN_IN, setup_root

from sensable.setup import parse_env
from sensable.storage.repo import Storage


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture(scope="module")
def database(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    """A setup root under `timescale`, and the URL and password file for the pinned TimescaleDB
    image it runs, moved to a loopback port."""
    d = setup_root(tmp_path_factory.mktemp("root"), SIGN_IN + "COMPOSE_PROFILES=timescale\n")
    password = (d / "secrets/postgres_password.txt").read_text().strip()
    port = _free_port()
    name = f"sensable-pgpass-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        [
            "docker", "run", "-d", "--rm", "--name", name,
            "-e", "POSTGRES_USER=sensable", "-e", "POSTGRES_DB=sensable",
            "-e", f"POSTGRES_PASSWORD={password}",
            "-p", f"127.0.0.1:{port}:5432", compose_image("timescale"),
        ],
        check=True,
        capture_output=True,
    )  # fmt: skip
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            ready = subprocess.run(
                ["docker", "exec", name, "pg_isready", "-h", "127.0.0.1", "-U", "sensable"],
                capture_output=True,
            )
            if ready.returncode == 0:
                break
            time.sleep(1)
        here = f"127.0.0.1:{port}"
        url = parse_env(d / "data/app.env")["SENSABLE_DATABASE_URL"].replace("timescale:5432", here)
        pgpass = d / "pgpass"
        shutil.copy2(d / "secrets/pgpass", pgpass)  # keeps the mode setup gave it
        pgpass.write_text((d / "secrets/pgpass").read_text().replace("timescale:5432", here, 1))
        yield url, pgpass
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


async def _connect(url: str) -> None:
    storage = await Storage.open(url)
    await storage.close()


def test_storage_connects_with_the_password_file(database, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    url, pgpass = database
    assert "@" in url and ":" not in url.split("//", 1)[1].split("@", 1)[0], "no password in it"
    monkeypatch.setenv("PGPASSFILE", str(pgpass))
    asyncio.run(_connect(url))


def test_storage_fails_without_the_password_file(database, monkeypatch, tmp_path: Path) -> None:  # type: ignore[no-untyped-def]
    url, _ = database
    monkeypatch.setenv("PGPASSFILE", str(tmp_path / "missing"))
    with pytest.raises(Exception, match="password"):
        asyncio.run(_connect(url))
