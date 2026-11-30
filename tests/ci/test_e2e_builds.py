# SPDX-License-Identifier: Apache-2.0
"""The e2e runners build the app and simulator images every run (issue #94).

Each runner runs against a fake `docker` that reports every image as present, which is the case
where only a forced build picks up the working tree, and that stops the run at the first
container it would start.
"""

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


@pytest.mark.parametrize("runner", ["run.sh", "proxy.sh"])
def test_runner_builds_app_and_simulator_before_starting_a_container(
    tmp_path: Path, runner: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    log = tmp_path / "docker.log"
    r = subprocess.run(
        ["bash", str(ROOT / "tests" / "e2e" / runner)],
        env={
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_DOCKER_LOG": str(log),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    calls = log.read_text().splitlines()
    first_run = next((i for i, c in enumerate(calls) if c.startswith("run ")), None)
    assert first_run is not None, (r.stdout, r.stderr, calls)
    builds = [c.split() for c in calls[:first_run] if c.startswith("compose build")]
    assert any({"app", "simulator"} <= set(b) for b in builds), calls
