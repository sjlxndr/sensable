# SPDX-License-Identifier: Apache-2.0
"""`./sensable backup` and `./sensable restore` against a fake `docker`
(docs/specs/backup-restore.md, acceptance criteria 4 to 11).

The fake records every `docker` call. `compose ps --services --status running` lists the services
named in FAKE_RUNNING, so a test chooses what is running. FAKE_FAIL_EXEC makes every
`compose exec` fail; FAKE_SLOW_EXEC makes it leave the SQLite snapshot behind and hang, and
FAKE_SLOW_STOP makes `compose stop` hang, so a test can interrupt a backup there. `_tar_shim` does
the same for one `tar` invocation. The round trips against real Docker are in
test_backup_roundtrip.py.
"""

from __future__ import annotations

import io
import os
import shutil
import signal
import stat
import subprocess
import tarfile
import time
from pathlib import Path

import pytest
from images import python_base

ROOT = Path(__file__).resolve().parents[2]

FAKE_DOCKER = r"""#!/usr/bin/env bash
printf 'PROFILES=%s ARGS=%s\n' "${COMPOSE_PROFILES:-}" "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
  "compose version --short") echo 2.40.0; exit 0 ;;
esac
if [[ "$*" == "compose ps --services --status running" ]]; then
  for s in ${FAKE_RUNNING:-}; do echo "$s"; done
  exit 0
fi
if [[ "$1 $2" == "compose exec" && -n "${FAKE_FAIL_EXEC:-}" ]]; then exit 1; fi
if [[ "$1 $2" == "compose exec" && -n "${FAKE_SLOW_EXEC:-}" ]]; then
  : > data/app/.sensable-backup.db; : > "$FAKE_SLOW_EXEC"; exec sleep 30
fi
if [[ "$1 $2" == "compose stop" && -n "${FAKE_SLOW_STOP:-}" ]]; then
  : > "$FAKE_SLOW_STOP"; exec sleep 30
fi
exit 0
"""

ALLOWED_TREE = {
    ".env": b"COMPOSE_PROFILES=zigbee\n",
    "config/sensable.yaml": b"site:\n  name: restored\n",
    "secrets/vapid_private.pem": b"restored-key\n",
    "data/app/sensable.db": b"restored-db\n",
    "data/z2m/configuration.yaml": b"network_key: restored\n",
}


def _repo(tmp_path: Path) -> Path:
    work = tmp_path / "work"
    (work / "config").mkdir(parents=True)
    (work / "config" / "sensable.yaml").write_text("site:\n  name: current\n")
    (work / "config" / "sensable.example.yaml").write_text("tracked\n")
    (work / ".env").write_text("COMPOSE_PROFILES=zigbee\n")
    (work / "secrets").mkdir()
    (work / "secrets" / "vapid_private.pem").write_text("current-key\n")
    (work / "data" / "app").mkdir(parents=True)
    (work / "data" / "app" / "sensable.db").write_text("current-db\n")
    (work / "data" / "app" / "sensable.db-wal").write_text("current-wal\n")
    (work / "data" / "z2m").mkdir()
    (work / "data" / "z2m" / "configuration.yaml").write_text("network_key: current\n")
    (work / "data" / "postgres" / "pgdata").mkdir(parents=True)
    (work / "data" / "postgres" / "pgdata" / "PG_VERSION").write_text("17\n")
    (work / "data" / "pomerium" / "autocert").mkdir(parents=True)
    (work / "data" / "pomerium" / "autocert" / "acme-account.key").write_text("acme\n")
    (work / "data" / "deploy").mkdir()
    (work / "data" / "deploy" / "active_color").write_text("blue\n")
    (work / "data" / "only-in-current").write_text("stale\n")
    (work / "sensable").write_text((ROOT / "sensable").read_text())
    (work / "sensable").chmod(0o755)
    (work / "compose.yaml").write_text("services: {}\n")
    return work


def run(
    work: Path, *args: str, stdin: str = "", **extra: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    bin_dir = work / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    log = work / "docker.log"
    log.write_text("")
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE_DOCKER_LOG": str(log), **extra}
    r = subprocess.run(
        [str(work / "sensable"), *args],
        cwd=work,
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    return r, log.read_text().splitlines()


def calls(lines: list[str]) -> list[str]:
    return [ln.split("ARGS=", 1)[1] for ln in lines if "ARGS=" in ln]


def _tree(root: Path) -> dict[str, bytes | None]:
    """Every path under the four restored paths, with its content (None for a directory)."""
    out: dict[str, bytes | None] = {}
    for top in (".env", "config/sensable.yaml", "secrets", "data"):
        p = root / top
        if p.is_file():
            out[top] = p.read_bytes()
        elif p.is_dir():
            out[top] = None
            for q in p.rglob("*"):
                out[str(q.relative_to(root))] = q.read_bytes() if q.is_file() else None
    return out


def _member(
    tf: tarfile.TarFile, name: str, data: bytes = b"x", mode: int = 0o600, **kw: object
) -> None:
    info = tarfile.TarInfo(name)
    info.mode = mode
    for k, v in kw.items():
        setattr(info, k, v)
    if info.type in (tarfile.REGTYPE, tarfile.AREGTYPE):
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    else:
        tf.addfile(info)


def _archive(path: Path, extra: list[dict] | None = None, omit: str | None = None) -> Path:
    """A gzip tar holding ALLOWED_TREE (less `omit`) and then the `extra` members."""
    with tarfile.open(path, "w:gz") as tf:
        for d in ("secrets", "data", "data/app", "data/z2m"):
            if omit and (d == omit or d.startswith(omit + "/")):
                continue
            _member(tf, d, type=tarfile.DIRTYPE, mode=0o700)
        for name, data in ALLOWED_TREE.items():
            if omit and (name == omit or name.startswith(omit + "/")):
                continue
            _member(tf, name, data)
        for m in extra or []:
            _member(tf, **m)
    return path


def _restore(work: Path, archive: Path, **extra: str):
    return run(work, "restore", str(archive), stdin="restore\n", **extra)


def _tar_shim(work: Path, first_arg: str, then: str) -> None:
    """A `tar` that runs the real one, then runs `then` when its first argument is `first_arg`."""
    real = shutil.which("tar")
    bin_dir = work / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "tar").write_text(
        f'#!/usr/bin/env bash\nif [[ "$1" == {first_arg} ]]; then {real} "$@"; {then}; fi\n'
        f'exec {real} "$@"\n'
    )
    (bin_dir / "tar").chmod(0o755)


# ---- criterion 6: refusals change nothing and call no docker after the version check ----
REFUSED: dict[str, list[dict]] = {
    "outside: sensable": [{"name": "sensable", "data": b"#!/bin/sh\n"}],
    "outside: compose.yaml": [{"name": "compose.yaml"}],
    "outside: config/other.yaml": [{"name": "config/other.yaml"}],
    "outside: bare config dir": [{"name": "config", "type": tarfile.DIRTYPE, "mode": 0o700}],
    "dotdot": [{"name": "data/../sensable"}],
    "absolute": [{"name": "{tmp}/escaped"}],
    "symlink": [{"name": "data/link", "type": tarfile.SYMTYPE, "linkname": "/etc/passwd"}],
    "hardlink": [{"name": "data/hard", "type": tarfile.LNKTYPE, "linkname": ".env"}],
    "char device": [{"name": "data/null", "type": tarfile.CHRTYPE, "devmajor": 1, "devminor": 3}],
    "fifo": [{"name": "data/fifo", "type": tarfile.FIFOTYPE}],
    "setuid": [{"name": "data/suid", "mode": 0o4755}],
    "setgid": [{"name": "data/sgid", "mode": 0o2755}],
    "sticky dir": [{"name": "data/sticky", "type": tarfile.DIRTYPE, "mode": 0o1777}],
}


@pytest.mark.parametrize("case", sorted(REFUSED))
def test_restore_refuses_and_changes_nothing(tmp_path: Path, case: str) -> None:
    work = _repo(tmp_path)
    members = [{**m, "name": m["name"].replace("{tmp}", str(tmp_path))} for m in REFUSED[case]]
    archive = _archive(tmp_path / "a.tar.gz", members)
    before = _tree(work)
    # No answer to the prompt: only the archive check can name the refusal.
    r, lines = run(work, "restore", str(archive))
    assert r.returncode != 0, r.stdout
    assert "refusing" in r.stderr
    assert calls(lines) == ["compose version --short"]
    assert _tree(work) == before
    assert not (work / "backups").exists()
    assert not (tmp_path / "escaped").exists()


@pytest.mark.parametrize(
    "omit", [".env", "config/sensable.yaml", "secrets", "data"], ids=lambda o: f"no {o}"
)
def test_restore_refuses_an_archive_missing_a_restored_path(tmp_path: Path, omit: str) -> None:
    work = _repo(tmp_path)
    archive = _archive(tmp_path / "a.tar.gz", omit=omit)
    before = _tree(work)
    r, lines = _restore(work, archive)
    assert r.returncode != 0, r.stdout
    assert calls(lines) == ["compose version --short"]
    assert _tree(work) == before


def test_restore_refuses_a_file_that_is_not_a_gzip_tar(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    bogus = tmp_path / "a.tar.gz"
    bogus.write_text("not an archive\n")
    before = _tree(work)
    r, lines = _restore(work, bogus)
    assert r.returncode != 0
    assert calls(lines) == ["compose version --short"]
    assert _tree(work) == before


def test_restore_refuses_a_truncated_archive(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    good = _archive(tmp_path / "good.tar.gz", [{"name": "data/big", "data": os.urandom(200_000)}])
    cut = tmp_path / "cut.tar.gz"
    cut.write_bytes(good.read_bytes()[: good.stat().st_size // 2])
    before = _tree(work)
    r, lines = _restore(work, cut)
    assert r.returncode != 0
    assert calls(lines) == ["compose version --short"]
    assert _tree(work) == before


# ---- criteria 7 and 9: a successful restore replaces, keeps the previous tree, runs down ----
def test_restore_replaces_the_tree_and_keeps_the_previous_one(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    previous = _tree(work)
    archive = _archive(tmp_path / "a.tar.gz")
    r, lines = _restore(work, archive)
    assert r.returncode == 0, r.stderr

    restored = _tree(work)
    for name, data in ALLOWED_TREE.items():
        assert restored[name] == data
    # Nothing from the current data/ survives beside the restored files, but the ACME state does.
    assert not (work / "data" / "only-in-current").exists()
    assert not (work / "data" / "app" / "sensable.db-wal").exists()
    assert not (work / "data" / "postgres").exists()
    autocert = work / "data" / "pomerium" / "autocert" / "acme-account.key"
    assert autocert.read_text() == "acme\n"
    # The tracked file beside config/sensable.yaml is untouched.
    assert (work / "config" / "sensable.example.yaml").read_text() == "tracked\n"

    kept = list((work / "backups").glob("restore-previous-*"))
    assert len(kept) == 1
    assert str(kept[0].relative_to(work)) in r.stdout
    assert stat.S_IMODE(kept[0].stat().st_mode) == 0o700
    moved = _tree(kept[0])
    for name, data in previous.items():
        if name.startswith("data/pomerium/autocert"):
            continue
        assert moved[name] == data, name

    downs = [ln for ln in lines if "ARGS=compose down" in ln]
    assert len(downs) == 1
    profiles = downs[0].split("PROFILES=", 1)[1].split(" ARGS=", 1)[0].split(",")
    assert {"blue", "green", "zigbee"} <= set(profiles)


# ---- criterion 8: a failed extraction puts the previous tree back ----
@pytest.mark.parametrize("had_secrets", [True, False], ids=["all present", "no secrets before"])
def test_restore_puts_the_previous_tree_back_when_extraction_fails(
    tmp_path: Path, had_secrets: bool
) -> None:
    work = _repo(tmp_path)
    if not had_secrets:
        shutil.rmtree(work / "secrets")
    before = _tree(work)
    archive = _archive(tmp_path / "a.tar.gz")
    _tar_shim(work, "-xzf", "exit 2")  # extracts, then fails
    r, _ = _restore(work, archive)
    assert r.returncode != 0
    assert str(archive) in r.stderr
    assert _tree(work) == before
    assert not list((work / "backups").glob("restore-previous-*/*"))


# ---- criterion 4: with nothing running, the database files are copied as they are ----
def _members(archive: Path) -> dict[str, tarfile.TarInfo]:
    with tarfile.open(archive) as tf:
        return {m.name.rstrip("/"): m for m in tf.getmembers()}


def test_backup_with_nothing_running_copies_the_files(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    r, lines = run(work, "backup")
    assert r.returncode == 0, r.stderr
    [archive] = (work / "backups").glob("sensable-*.tar.gz")
    names = _members(archive)
    for name in (
        ".env",
        "config/sensable.yaml",
        "secrets/vapid_private.pem",
        "data/app/sensable.db",
        "data/app/sensable.db-wal",
        "data/postgres/pgdata/PG_VERSION",
        "data/z2m/configuration.yaml",
    ):
        assert name in names, name
    assert not any(n.startswith("data/pomerium/autocert") for n in names)
    assert "config/sensable.example.yaml" not in names
    assert not any(c.startswith(("compose stop", "compose exec")) for c in calls(lines))


# ---- criterion 5: modes, and a failed backup leaves nothing behind ----
def test_backup_is_private_to_its_owner(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    r, _ = run(work, "backup")
    assert r.returncode == 0, r.stderr
    assert stat.S_IMODE((work / "backups").stat().st_mode) == 0o700
    [archive] = (work / "backups").glob("sensable-*.tar.gz")
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600
    assert sorted(p.name for p in (work / "backups").iterdir()) == [archive.name]


def test_a_failed_database_copy_leaves_no_archive(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    r, _ = run(work, "backup", FAKE_RUNNING="timescale", FAKE_FAIL_EXEC="1")
    assert r.returncode != 0
    assert list((work / "backups").iterdir()) == []


def test_a_failed_archive_write_leaves_no_partial(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    _tar_shim(work, "-czf", "exit 2")  # writes the .partial, then fails
    r, _ = run(work, "backup")
    assert r.returncode != 0
    assert list((work / "backups").iterdir()) == []


@pytest.mark.parametrize("status,ok", [(1, True), (2, False)], ids=["changed", "fatal"])
def test_a_file_changing_during_the_copy_is_not_a_failure(
    tmp_path: Path, status: int, ok: bool
) -> None:
    work = _repo(tmp_path)
    # GNU tar exits 1 when a file changed as it was read, and 2 on a fatal error.
    _tar_shim(work, "-cf", f"exit {status}")
    r, _ = run(work, "backup")
    assert (r.returncode == 0) is ok, r.stderr
    assert len(list((work / "backups").glob("sensable-*.tar.gz"))) == int(ok)


def test_zigbee2mqtt_is_restarted_when_its_copy_fails(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    unreadable = work / "data" / "z2m" / "database.db"
    unreadable.write_text("x")
    unreadable.chmod(0)
    try:
        r, lines = run(work, "backup", FAKE_RUNNING="zigbee2mqtt")
    finally:
        unreadable.chmod(0o600)
    assert r.returncode != 0
    c = calls(lines)
    assert "compose stop zigbee2mqtt" in c
    assert c.index("compose start zigbee2mqtt") > c.index("compose stop zigbee2mqtt")
    assert list((work / "backups").iterdir()) == []


# ---- criterion 11: interrupted by TERM ----
def _popen(work: Path, *args: str, **extra: str) -> subprocess.Popen[str]:
    bin_dir = work / "fakebin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    (work / "docker.log").write_text("")
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "FAKE_DOCKER_LOG": str(work / "docker.log"), **extra}
    return subprocess.Popen(
        [str(work / "sensable"), *args],
        cwd=work,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )


def _terminate(p: subprocess.Popen[str]) -> None:
    """TERM to the command's whole process group, as Ctrl-C or a service manager signals it."""
    os.killpg(p.pid, signal.SIGTERM)
    p.communicate(timeout=20)


def _wait_for(path: Path, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while not path.exists():
        assert time.monotonic() < deadline, f"{path} never appeared"
        time.sleep(0.05)


def test_a_terminated_sqlite_copy_leaves_no_snapshot(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    marker = tmp_path / "in-exec"
    # The snapshot is half written in data/app when the backup is stopped.
    p = _popen(work, "backup", FAKE_RUNNING="app-blue", FAKE_SLOW_EXEC=str(marker))
    _wait_for(marker)
    assert (work / "data" / "app" / ".sensable-backup.db").exists()
    _terminate(p)
    assert p.returncode != 0
    assert list((work / "backups").iterdir()) == []
    assert not (work / "data" / "app" / ".sensable-backup.db").exists()


def test_a_terminated_backup_starts_zigbee2mqtt_again(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    marker = tmp_path / "in-stop"
    p = _popen(work, "backup", FAKE_RUNNING="zigbee2mqtt", FAKE_SLOW_STOP=str(marker))
    _wait_for(marker)
    _terminate(p)
    assert p.returncode != 0
    assert list((work / "backups").iterdir()) == []
    c = calls((work / "docker.log").read_text().splitlines())
    assert c.index("compose start zigbee2mqtt") > c.index("compose stop zigbee2mqtt")


def test_a_terminated_restore_puts_the_previous_tree_back(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    before = _tree(work)
    archive = _archive(tmp_path / "a.tar.gz")
    marker = tmp_path / "in-extract"
    _tar_shim(work, "-xzf", f": > {marker}; exec sleep 30")  # extracts, then hangs
    p = _popen(work, "restore", str(archive))
    assert p.stdin is not None
    p.stdin.write("restore\n")
    p.stdin.flush()
    _wait_for(marker)
    _terminate(p)
    assert p.returncode != 0
    assert _tree(work) == before


# ---- criterion 10: run as root, no mode comes from the archive, and the user owns the result ----
def test_restore_as_root_takes_no_owner_or_mode_from_the_archive(tmp_path: Path) -> None:
    work = _repo(tmp_path)
    _archive(work / "a.tar.gz", [{"name": "data/wide", "mode": 0o777, "uid": 4242, "gid": 4242}])
    bin_dir = work / "fakebin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    uid, gid = os.getuid(), os.getgid()
    script = (
        f"PATH=/work/fakebin:$PATH FAKE_DOCKER_LOG=/work/docker.log SENSABLE_UID=4321 "
        f"SENSABLE_GID=4321 ./sensable restore a.tar.gz <<< restore; rc=$?; "
        f"stat -c '%u %a' data/wide > /work/wide.stat; "
        f"stat -c '%u' backups backups/restore-previous-* backups/restore-previous-*/config "
        f"> /work/backups.stat; "
        f"chown -R {uid}:{gid} /work; exit $rc"
    )
    r = subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--user",
            "0:0",
            "-v",
            f"{work}:/work",
            "-w",
            "/work",
            python_base(),
            "bash",
            "-c",
            script,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
    owner, mode = (work / "wide.stat").read_text().split()
    assert owner == "4321"
    assert int(mode, 8) & 0o077 == 0
    # The stack's user can back up again and delete the previous tree without sudo.
    assert (work / "backups.stat").read_text().split() == ["4321", "4321", "4321"]
