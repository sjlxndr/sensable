# SPDX-License-Identifier: Apache-2.0
"""The app image's build context, the repository root, leaves out the site's secrets, config and
state, so a build never sends them to the Docker daemon or a remote builder (#253).

Docker itself applies the repository's `.dockerignore` to a stand-in tree holding those files: a
build that copies its whole context into a scratch image is exported, and what arrives is what a
real build would send.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

SITE_FILES = [
    ".env",
    "web/.env",
    "web/.env.local",
    "secrets/vapid_private.pem",
    "config/sensable.yaml",
    "data/sensable.db",
    "data/z2m/coordinator_backup.json",
    "backups/sensable-20261210-000000.tar.gz",
]
# Files the build copies, and the examples beside the excluded files, must still arrive.
BUILD_FILES = [
    "app/pyproject.toml",
    "app/requirements.txt",
    "simulator/requirements.txt",
    "web/package.json",
    ".env.example",
    "config/sensable.example.yaml",
]


def test_site_files_never_reach_the_build(tmp_path: Path) -> None:
    ctx = tmp_path / "context"
    for rel in SITE_FILES + BUILD_FILES:
        (ctx / rel).parent.mkdir(parents=True, exist_ok=True)
        (ctx / rel).write_text("x\n")
    shutil.copy(ROOT / ".dockerignore", ctx / ".dockerignore")
    dockerfile = tmp_path / "Dockerfile"
    dockerfile.write_text("FROM scratch\nCOPY . /\n")
    out = tmp_path / "out"
    r = subprocess.run(
        ["docker", "buildx", "build", "-q", "-f", str(dockerfile), "-o", f"type=local,dest={out}",
         str(ctx)],
        capture_output=True,
        text=True,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    arrived = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert arrived & set(SITE_FILES) == set()
    assert set(BUILD_FILES) <= arrived
