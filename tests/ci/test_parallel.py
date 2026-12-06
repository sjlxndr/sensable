# SPDX-License-Identifier: Apache-2.0
"""`.github/parallel`'s `run_parallel` (docs/specs/parallel-local-suite.md, Acceptance 1), run in
a real `set -euo pipefail` bash with steps defined by each test."""

import os
import signal
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def script(tmp_path: Path, steps: str, names: str, errexit: bool = True) -> str:
    prelude = "set -euo pipefail\n" if errexit else ""
    return (
        f"{prelude}source {ROOT / '.github' / 'parallel'}\n"
        f"cd {tmp_path}\n"
        f"{steps}\n"
        f"run_parallel {tmp_path / 'logs'} {names}\n"
        "echo after-run_parallel\n"
    )


def run(
    tmp_path: Path, steps: str, names: str, errexit: bool = True
) -> subprocess.CompletedProcess[str]:
    (tmp_path / "logs").mkdir()
    return subprocess.run(
        ["bash", "-c", script(tmp_path, steps, names, errexit)],
        capture_output=True,
        text=True,
        timeout=60,
    )


# Each step marks itself ready, then waits up to 10 s for the other: run one after the other,
# the first never sees the second and fails.
MEET = """
meet() {
  touch "$1.ready"
  for _ in $(seq 100); do [[ -e "$2.ready" ]] && return 0; sleep 0.1; done
  echo "never met $2"
  return 1
}
a() { echo a-out; meet a b; }
b() { echo b-out; meet b a; }
"""


def test_it_runs_the_steps_at_once_and_prints_each_log_in_the_order_given(tmp_path: Path) -> None:
    r = run(tmp_path, MEET, "b a")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    assert "never met" not in out
    assert out.index("--- b: passed") < out.index("b-out") < out.index("--- a: passed")
    assert out.index("--- a: passed") < out.index("a-out") < out.index("after-run_parallel")


def test_a_failing_step_stops_at_its_first_failing_command(tmp_path: Path) -> None:
    # A caller without errexit, so the step's own `set -euo pipefail` is what stops it.
    steps = "bad() { echo before; false | true; false; echo past-the-failure; }"
    r = run(tmp_path, steps, "bad", errexit=False)
    assert "before" in r.stdout
    assert "past-the-failure" not in r.stdout
    assert "--- bad: failed" in r.stdout
    assert "run_parallel: failed: bad" in r.stderr


def test_it_fails_naming_every_failed_step_once_all_have_finished(tmp_path: Path) -> None:
    steps = """
one() { false; }
slow() { sleep 1; touch slow.done; echo slow-out; }
two() { echo two-out; return 3; }
"""
    r = run(tmp_path, steps, "one slow two")
    assert r.returncode != 0
    assert (tmp_path / "slow.done").exists()
    assert "--- one: failed" in r.stdout
    assert "--- slow: passed" in r.stdout
    assert "--- two: failed" in r.stdout
    assert "slow-out" in r.stdout and "two-out" in r.stdout
    assert "run_parallel: failed: one two" in r.stderr
    assert "after-run_parallel" not in r.stdout


def test_terminated_it_leaves_no_steps_process_running(tmp_path: Path) -> None:
    steps = """
held() { sleep 300 & echo $! > held.pid; wait; }
"""
    (tmp_path / "logs").mkdir()
    p = subprocess.Popen(["bash", "-c", script(tmp_path, steps, "held")])
    pid_file = tmp_path / "held.pid"
    for _ in range(100):
        if pid_file.exists() and pid_file.read_text().strip():
            break
        time.sleep(0.1)
    child = int(pid_file.read_text())
    os.kill(p.pid, signal.SIGTERM)
    assert p.wait(timeout=10) != 0
    for _ in range(50):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            return
        time.sleep(0.1)
    os.kill(child, signal.SIGKILL)
    raise AssertionError("the step's sleep outlived run_parallel")
