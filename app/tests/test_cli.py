# SPDX-License-Identifier: Apache-2.0
"""The `./sensable` wrapper's preflight checks, run against a stub `docker` on PATH."""

from __future__ import annotations

import os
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
