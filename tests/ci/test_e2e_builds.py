# SPDX-License-Identifier: Apache-2.0
"""The e2e runners build their images every run, under a tag of their own (issue #94), and wait
for any other e2e run by the same user, whose compose project and image tags they share
(issue #135).

Each runner runs against a fake `docker` that reports every image as present, which is the case
where only a forced build picks up the working tree, and that stops the run at the first
container it would start. run.sh first reads the Playwright version from `.venv`, so these need
the `playwright` package there, as the local suite and `make dev-setup` install it.
"""

import fcntl
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

FAKE_DOCKER = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >> "$FAKE_DOCKER_LOG"
[[ "$*" == "compose version --short" ]] && echo 2.40.0
[[ "$1" == run ]] && exit 97
exit 0
"""


@pytest.mark.parametrize(
    ("runner", "images"),
    [("run.sh", {"app-blue", "simulator", "browser"}), ("proxy.sh", {"app-blue", "simulator"})],
)
def test_runner_builds_its_images_before_starting_a_container(
    tmp_path: Path, runner: str, images: set[str]
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    r = subprocess.run(
        ["bash", str(ROOT / "tests" / "e2e" / runner)],
        env={
            **{
                k: v
                for k, v in os.environ.items()
                if k not in ("SENSABLE_IMAGE", "SENSABLE_VERSION")
            },
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
            "XDG_RUNTIME_DIR": str(tmp_path),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    calls = log.read_text().splitlines()
    first_run = next((i for i, c in enumerate(calls) if c.startswith("run ")), None)
    assert first_run is not None, (r.stdout, r.stderr, calls)
    builds = [c.split() for c in calls[:first_run] if c.startswith("compose build")]
    assert any(images <= set(b) for b in builds), calls
    # A by-hand run neither runs nor replaces the operator's sensable:local.
    assert not [c for c in calls if "sensable:local" in c], calls


@pytest.mark.parametrize("runner", ["run.sh", "proxy.sh"])
def test_runner_waits_for_another_e2e_run_by_the_same_user(tmp_path: Path, runner: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    env = {
        **{k: v for k, v in os.environ.items() if k not in ("SENSABLE_IMAGE", "SENSABLE_VERSION")},
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "FAKE_DOCKER_LOG": str(log),
        "XDG_RUNTIME_DIR": str(tmp_path),
    }
    with (tmp_path / "sensable-e2e.lock").open("w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        p = subprocess.Popen(
            ["bash", str(ROOT / "tests" / "e2e" / runner)],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                p.wait(timeout=3)
            assert not log.exists(), log.read_text()
        except BaseException:
            p.kill()
            raise
    try:
        out, err = p.communicate(timeout=60)
    finally:
        p.kill()
    assert "waiting for another e2e run" in err, err
    assert log.read_text().splitlines(), (out, err)
