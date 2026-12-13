# SPDX-License-Identifier: Apache-2.0
"""Every service has a memory limit, the app and TimescaleDB get time to stop, and Postgres's
memory settings hold under the limit whatever tuned its data directory. Spec:
docs/specs/resource-limits.md, In scope items 4 to 7."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

from sensable.config import Settings

ROOT = Path(__file__).resolve().parents[2]

LIMITS = {
    "mosquitto": "128m",
    "zigbee2mqtt": "512m",
    "app-blue": "768m",
    "app-green": "768m",
    "ingress": "256m",
    "pomerium-render": "256m",
    "pomerium": "1g",
    "cloudflared": "256m",
    "simulator": "256m",
    "timescale": "1g",
}

# What the timescale service's command must set, as `current_setting` prints it.
POSTGRES = {
    "shared_buffers": "256MB",
    "effective_cache_size": "768MB",
    "work_mem": "8MB",
    "maintenance_work_mem": "128MB",
    "max_parallel_workers_per_gather": "2",
    "max_parallel_workers": "4",
    "autovacuum_max_workers": "3",
    "max_connections": "100",
}


def _bytes(size: str) -> int:
    n, unit = re.fullmatch(r"(\d+)([kmg]?)", size).groups()  # type: ignore[union-attr]
    return int(n) * 1024 ** " kmg".index(unit or " ")


def _seconds(duration: str) -> int:
    m = re.fullmatch(r"(?:(\d+)m)?(?:(\d+)s)?", duration)
    assert m and duration, duration
    return int(m.group(1) or 0) * 60 + int(m.group(2) or 0)


@pytest.fixture(scope="module")
def services(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """`docker compose config` of compose.yaml with every profile enabled."""
    d = tmp_path_factory.mktemp("compose")
    shutil.copy2(ROOT / "compose.yaml", d / "compose.yaml")
    for stub in ("secrets/pomerium.env", "data/app.env"):
        (d / stub).parent.mkdir(parents=True, exist_ok=True)
        (d / stub).touch()
    (d / ".env").write_text("")
    out = subprocess.run(
        ["docker", "compose", "--profile", "*", "config", "--format", "json"],
        cwd=d,
        env={"PATH": os.environ["PATH"], "HOME": os.environ["HOME"]},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)["services"]


def test_every_service_has_its_memory_limit(services: dict) -> None:
    assert sorted(services) == sorted(LIMITS)
    got = {name: int(svc.get("mem_limit", 0)) for name, svc in services.items()}
    assert got == {name: _bytes(size) for name, size in LIMITS.items()}


def test_the_app_has_time_to_finish_its_demotion(services: dict) -> None:
    from sensable.__main__ import SHUTDOWN_GRACE

    need = SHUTDOWN_GRACE + Settings().drain_grace_seconds + 5
    for color in ("app-blue", "app-green"):
        assert _seconds(services[color].get("stop_grace_period", "")) >= need


def test_timescale_has_time_to_checkpoint(services: dict) -> None:
    assert _seconds(services["timescale"].get("stop_grace_period", "")) == 60


def _settings_under_the_limit(services: dict, env: dict[str, str]) -> tuple[dict, str]:
    """Start the timescale service's image with its command and memory limit on a new data
    directory; return each setting in POSTGRES with its source, and the postgresql.conf that
    the image's timescaledb-tune wrote."""
    svc = services["timescale"]
    name = f"sensable-probe-limits-{uuid.uuid4().hex[:8]}"
    env_args = [
        a for k, v in {"POSTGRES_PASSWORD": "probe", **env}.items() for a in ("-e", f"{k}={v}")
    ]
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--name",
            name,
            "--memory",
            str(svc["mem_limit"]),
            *env_args,
            svc["image"],
            *svc["command"],
        ],
        check=True,
        capture_output=True,
    )
    try:
        deadline = time.monotonic() + 120
        query = "SELECT name, current_setting(name), source FROM pg_settings"
        while True:
            r = subprocess.run(
                [
                    "docker",
                    "exec",
                    "-e",
                    "PGPASSWORD=probe",
                    name,
                    "psql",
                    "-U",
                    "postgres",
                    "-h",
                    "127.0.0.1",
                    "-At",
                    "-F",
                    "|",
                    "-c",
                    query,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            if r.returncode == 0 and r.stdout.strip():
                break
            assert time.monotonic() < deadline, r.stderr
            time.sleep(1)
        conf = subprocess.run(
            ["docker", "exec", name, "sh", "-c", 'cat "$PGDATA/postgresql.conf"'],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        got = {}
        for line in r.stdout.strip().splitlines():
            n, value, source = line.split("|")
            if n in POSTGRES:
                got[n] = (value, source)
        return got, conf
    finally:
        subprocess.run(["docker", "rm", "-f", "-v", name], capture_output=True, check=False)


def _conf(conf: str, name: str) -> str:
    m = re.search(rf"^{name} = (\S+)", conf, re.M)
    assert m, f"timescaledb-tune wrote no {name}"
    return m.group(1)


def test_postgres_settings_hold_on_a_new_data_directory(services: dict) -> None:
    got, conf = _settings_under_the_limit(services, {})
    assert _conf(conf, "max_connections") == "25"  # what the tune picks for 1 GB
    assert got == {n: (v, "command line") for n, v in POSTGRES.items()}


def test_postgres_settings_hold_on_a_directory_tuned_for_64_gb(services: dict) -> None:
    got, conf = _settings_under_the_limit(
        services, {"TS_TUNE_MEMORY": "64GB", "TS_TUNE_NUM_CPUS": "16"}
    )
    assert _conf(conf, "shared_buffers") == "16GB"
    assert got == {n: (v, "command line") for n, v in POSTGRES.items()}


def test_the_readme_calls_a_pi_untested() -> None:
    readme = (ROOT / "README.md").read_text()
    requirements = readme.split("## Requirements", 1)[1].split("\n## ", 1)[0]
    assert "x86-64 or Raspberry Pi" not in requirements
    assert re.search(r"Raspberry Pi[^.]*untested", " ".join(requirements.split()))


def test_compose_says_how_to_raise_a_limit() -> None:
    header = (ROOT / "compose.yaml").read_text().split("\nname:", 1)[0]
    assert "mem_limit" in header
    assert "override" in header
    assert "COMPOSE_FILE" in header
