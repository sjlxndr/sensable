# SPDX-License-Identifier: Apache-2.0
"""The TimescaleDB role and database come from settings, so an install that began under another
name keeps it. Spec: docs/specs/transports.md, Phase 0, In scope item 5."""

import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _timescale(tmp_path: Path, env: str) -> dict:
    shutil.copy2(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    for stub in ("secrets/pomerium.env", "data/app.env"):
        (tmp_path / stub).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / stub).touch()
    (tmp_path / ".env").write_text(env)
    out = subprocess.run(
        ["docker", "compose", "--profile", "timescale", "config", "--format", "json"],
        cwd=tmp_path,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)["services"]["timescale"]


def test_the_names_default_to_sensable(tmp_path: Path):
    svc = _timescale(tmp_path, "")
    assert svc["environment"]["POSTGRES_USER"] == "sensable"
    assert svc["environment"]["POSTGRES_DB"] == "sensable"
    assert svc["healthcheck"]["test"] == ["CMD", "pg_isready", "-U", "sensable"]


def test_the_names_come_from_the_settings(tmp_path: Path):
    svc = _timescale(tmp_path, "SENSABLE_POSTGRES_USER=olduser\nSENSABLE_POSTGRES_DB=olddb\n")
    assert svc["environment"]["POSTGRES_USER"] == "olduser"
    assert svc["environment"]["POSTGRES_DB"] == "olddb"
    assert svc["healthcheck"]["test"] == ["CMD", "pg_isready", "-U", "olduser"]
