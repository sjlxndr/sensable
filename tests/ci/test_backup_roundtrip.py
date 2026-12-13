# SPDX-License-Identifier: Apache-2.0
"""`./sensable backup` of a running, writing stack, wiped and restored, against real Docker
(docs/specs/backup-restore.md, acceptance criteria 1 to 3).

The stack is a stand-in: the services keep the real ones' names, profiles, mounts, user, read_only
and tmpfs (STANDIN, which test_the_standin_matches_compose_yaml holds to compose.yaml), the app
color and Zigbee2MQTT run the app image's Python base, and timescale runs the image
compose.yaml ships. Each test is its own Compose project and publishes no port.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tarfile
import time
import uuid
from pathlib import Path

from images import compose_image, python_base

ROOT = Path(__file__).resolve().parents[2]
TIMESCALE_IMAGE = compose_image("timescale")

TMPFS = ["/tmp"]  # noqa: S108 (the containers' own tmpfs, as compose.yaml mounts it)
# What the stand-in copies from compose.yaml, per service: mounts, and PGDATA for timescale.
STANDIN = {
    "app-blue": {
        "profiles": ["blue"],
        "mounts": {"./data/app": "/data"},
        "read_only": True,
        "tmpfs": TMPFS,
    },
    "zigbee2mqtt": {
        "profiles": ["zigbee"],
        "mounts": {"./data/z2m": "/app/data"},
        "read_only": True,
        "tmpfs": TMPFS,
    },
    "timescale": {
        "profiles": ["timescale"],
        "mounts": {"./data/postgres": "/var/lib/postgresql/data"},
        "read_only": False,
        "pgdata": "/var/lib/postgresql/data/pgdata",
    },
}

# Holds rows committed to the WAL but never checkpointed into sensable.db, as a busy app does, and
# keeps writing while the backup runs.
SQLITE_WRITER = r"""
import os, sqlite3, time
db = sqlite3.connect("/data/sensable.db", isolation_level=None)
db.execute("PRAGMA journal_mode=WAL")
db.execute("PRAGMA wal_autocheckpoint=0")
db.execute("CREATE TABLE IF NOT EXISTS readings (id INTEGER PRIMARY KEY, v BLOB)")
for _ in range(2000):
    db.execute("INSERT INTO readings (v) VALUES (randomblob(200))")
n = db.execute("SELECT count(*) FROM readings").fetchone()[0]
with open("/data/ready.tmp", "w") as f:
    f.write(str(n))
os.replace("/data/ready.tmp", "/data/ready")
while True:
    db.execute("INSERT INTO readings (v) VALUES (randomblob(200))")
    time.sleep(0.005)
"""


def _compose_yaml(project: str) -> str:
    def svc(name: str, image: str, extra: str) -> str:
        s = STANDIN[name]
        vols = "".join(f"\n      - {h}:{c}" for h, c in s["mounts"].items())
        tmpfs = f"\n    tmpfs: {json.dumps(s['tmpfs'])}" if "tmpfs" in s else ""
        return (
            f"  {name}:\n    image: {image}\n    profiles: {json.dumps(s['profiles'])}\n"
            f'    user: "${{SENSABLE_UID:-1000}}:${{SENSABLE_GID:-1000}}"\n'
            f"    read_only: {str(s['read_only']).lower()}{tmpfs}\n"
            f"    init: true\n    network_mode: none\n    volumes:{vols}\n{extra}"
        )

    writer = json.dumps(SQLITE_WRITER)
    return (
        f"name: {project}\nservices:\n"
        + svc("app-blue", python_base(), f"    command: [python, -c, {writer}]\n")
        + svc("zigbee2mqtt", python_base(), "    command: [sleep, infinity]\n")
        + svc(
            "timescale",
            TIMESCALE_IMAGE,
            "    environment:\n      POSTGRES_USER: sensable\n      POSTGRES_DB: sensable\n"
            "      POSTGRES_PASSWORD: sensable\n"
            f"      PGDATA: {STANDIN['timescale']['pgdata']}\n",
        )
    )


def _work(tmp_path: Path, profiles: str) -> tuple[Path, dict[str, str]]:
    work = tmp_path / "work"
    project = f"sensable-bk-{uuid.uuid4().hex[:10]}"
    (work / "config").mkdir(parents=True)
    (work / "config" / "sensable.yaml").write_text("site:\n  name: t\n")
    (work / ".env").write_text(f"COMPOSE_PROFILES={profiles}\n")
    (work / "secrets").mkdir(mode=0o700)
    (work / "secrets" / "vapid_private.pem").write_text("key\n")
    for d in ("app", "z2m", "postgres", "deploy"):
        (work / "data" / d).mkdir(parents=True)
    (work / "data" / "deploy" / "active_color").write_text("blue\n")
    (work / "data" / "z2m" / "configuration.yaml").write_text("network_key: [1, 2, 3, 4]\n")
    (work / "compose.yaml").write_text(_compose_yaml(project))
    shutil.copy2(ROOT / "sensable", work / "sensable")
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ["HOME"],
        "SENSABLE_UID": str(os.getuid()),
        "SENSABLE_GID": str(os.getgid()),
    }
    return work, env


def dc(work: Path, env: dict[str, str], *args: str, check: bool = True) -> str:
    profiles = ["--profile", "blue", "--profile", "zigbee", "--profile", "timescale"]
    return subprocess.run(
        ["docker", "compose", *profiles, *args],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
        check=check,
    ).stdout


def sensable(work: Path, env: dict[str, str], *args: str, stdin: str = ""):
    return subprocess.run(
        [str(work / "sensable"), *args],
        cwd=work,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def wait_for(pred, timeout: float = 90) -> None:
    deadline = time.monotonic() + timeout
    while not pred():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.5)


def started_at(work: Path, env: dict[str, str], service: str) -> str:
    cid = dc(work, env, "ps", "-q", service).strip()
    out = subprocess.run(
        ["docker", "inspect", "-f", "{{.State.StartedAt}}", cid],
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout.strip()


def psql(work: Path, env: dict[str, str], sql: str) -> str:
    return dc(
        work,
        env,
        "exec",
        "-T",
        "timescale",
        "psql",
        "-U",
        "sensable",
        "-d",
        "sensable",
        "-Atc",
        sql,
    ).strip()


def pg_ready(work: Path, env: dict[str, str]) -> bool:
    r = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "timescale",
            "exec",
            "-T",
            "timescale",
            "pg_isready",
            "-q",
            "-h",
            "127.0.0.1",
            "-U",
            "sensable",
        ],
        cwd=work,
        env=env,
        capture_output=True,
        check=False,
    )
    return r.returncode == 0


def _archive_names(work: Path) -> set[str]:
    [archive] = (work / "backups").glob("sensable-*.tar.gz")
    with tarfile.open(archive) as tf:
        return {m.name.rstrip("/") for m in tf.getmembers()}


def _teardown(work: Path, env: dict[str, str]) -> None:
    dc(work, env, "down", "-v", "--remove-orphans", check=False)


# ---- criterion 1 and 3: SQLite ----
def test_sqlite_round_trip(tmp_path: Path) -> None:
    work, env = _work(tmp_path, "zigbee")
    try:
        dc(work, env, "up", "-d", "app-blue", "zigbee2mqtt")
        ready = work / "data" / "app" / "ready"
        wait_for(ready.exists)
        committed = int(ready.read_text())
        assert (work / "data" / "app" / "sensable.db-wal").stat().st_size > 0
        z2m_before = started_at(work, env, "zigbee2mqtt")

        r = sensable(work, env, "backup")
        assert r.returncode == 0, r.stdout + r.stderr
        # Nothing on stderr when it works, so a cron job that discards stdout mails only errors.
        assert r.stderr == ""

        # Zigbee2MQTT was stopped and started again, and is running.
        assert started_at(work, env, "zigbee2mqtt") != z2m_before
        assert dc(work, env, "ps", "-q", "zigbee2mqtt").strip()
        names = _archive_names(work)
        assert "data/app/sensable.db" in names
        assert not {"data/app/sensable.db-wal", "data/app/sensable.db-shm"} & names
        assert not any(n.startswith("data/app/.sensable-backup") for n in names)

        dc(work, env, "down")
        shutil.rmtree(work / "data")
        [archive] = (work / "backups").glob("sensable-*.tar.gz")
        r = sensable(work, env, "restore", str(archive), stdin="restore\n")
        assert r.returncode == 0, r.stdout + r.stderr

        db = sqlite3.connect(work / "data" / "app" / "sensable.db")
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("SELECT count(*) FROM readings").fetchone()[0] >= committed
        db.close()
        z2m = (work / "data" / "z2m" / "configuration.yaml").read_text()
        assert "network_key: [1, 2, 3, 4]" in z2m
    finally:
        _teardown(work, env)


# ---- criterion 3: Zigbee2MQTT comes back when its copy fails ----
def test_zigbee2mqtt_runs_again_after_a_failed_copy(tmp_path: Path) -> None:
    work, env = _work(tmp_path, "zigbee")
    unreadable = work / "data" / "z2m" / "database.db"
    unreadable.write_text("x")
    try:
        dc(work, env, "up", "-d", "zigbee2mqtt")
        unreadable.chmod(0)
        r = sensable(work, env, "backup")
        assert r.returncode != 0
        assert dc(work, env, "ps", "-q", "zigbee2mqtt").strip()
        assert list((work / "backups").iterdir()) == []
    finally:
        unreadable.chmod(0o600)
        _teardown(work, env)


# ---- criterion 2: TimescaleDB ----
def test_timescale_round_trip(tmp_path: Path) -> None:
    work, env = _work(tmp_path, "zigbee,timescale")
    try:
        dc(work, env, "up", "-d", "timescale", "zigbee2mqtt")
        wait_for(lambda: pg_ready(work, env))
        psql(work, env, "CREATE TABLE readings (id serial PRIMARY KEY, v text)")
        psql(work, env, "INSERT INTO readings (v) SELECT 'a' FROM generate_series(1, 5000)")
        psql(work, env, "CHECKPOINT")
        # Rows committed after the last checkpoint live only in the WAL.
        psql(work, env, "INSERT INTO readings (v) SELECT 'b' FROM generate_series(1, 5000)")
        committed = int(psql(work, env, "SELECT count(*) FROM readings"))
        writer = subprocess.Popen(
            [
                "docker",
                "compose",
                "--profile",
                "timescale",
                "exec",
                "-T",
                "timescale",
                "sh",
                "-c",
                'while :; do psql -U sensable -d sensable -qc "INSERT INTO readings (v) '
                "VALUES ('c')\" || exit 0; done",
            ],
            cwd=work,
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            r = sensable(work, env, "backup")
        finally:
            writer.terminate()
            writer.wait()
        assert r.returncode == 0, r.stdout + r.stderr
        assert r.stderr == ""
        assert "data/postgres/pgdata/backup_label" in _archive_names(work)

        dc(work, env, "down")
        shutil.rmtree(work / "data")
        [archive] = (work / "backups").glob("sensable-*.tar.gz")
        r = sensable(work, env, "restore", str(archive), stdin="restore\n")
        assert r.returncode == 0, r.stdout + r.stderr

        dc(work, env, "up", "-d", "timescale")
        wait_for(lambda: pg_ready(work, env))
        assert int(psql(work, env, "SELECT count(*) FROM readings")) >= committed
    finally:
        _teardown(work, env)


# ---- the stand-in copies compose.yaml ----
def _real_services(tmp_path: Path) -> dict:
    shutil.copy2(ROOT / "compose.yaml", tmp_path / "compose.yaml")
    for stub in ("secrets/pomerium.env", "data/app.env", "data/mosquitto.env"):
        (tmp_path / stub).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / stub).touch()
    (tmp_path / ".env").write_text("")
    out = subprocess.run(
        [
            "docker",
            "compose",
            "--profile",
            "blue",
            "--profile",
            "zigbee",
            "--profile",
            "timescale",
            "config",
            "--format",
            "json",
        ],
        cwd=tmp_path,
        env={
            "PATH": os.environ["PATH"],
            "HOME": os.environ["HOME"],
            "SENSABLE_UID": "4321",
            "SENSABLE_GID": "4321",
        },
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return json.loads(out)["services"]


def test_the_standin_matches_compose_yaml(tmp_path: Path) -> None:
    real = _real_services(tmp_path)
    for name, want in STANDIN.items():
        svc = real[name]
        mounts = {
            str(Path(v["source"]).relative_to(tmp_path)): v["target"]
            for v in svc["volumes"]
            if v["type"] == "bind" and Path(v["source"]).is_relative_to(tmp_path)
        }
        for host, target in want["mounts"].items():
            assert mounts.get(host.removeprefix("./")) == target, (name, host)
        assert svc["profiles"] == want["profiles"], name
        assert svc["user"] == "4321:4321", name
        assert bool(svc.get("read_only")) is want["read_only"], name
        if "tmpfs" in want:
            assert svc["tmpfs"] == want["tmpfs"], name
        if "pgdata" in want:
            assert svc["environment"]["PGDATA"] == want["pgdata"]
