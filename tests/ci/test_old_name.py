# SPDX-License-Identifier: Apache-2.0
"""No tracked file outside docs/ and CHANGELOG.md names the project's old name, in its path or
its content. The property is textual: the rename is complete when the name appears nowhere.
Spec: docs/specs/transports.md, Phase 0, In scope item 1."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = re.compile(r"zbui|zbsim", re.IGNORECASE)
EXEMPT = ("docs/", "CHANGELOG.md", "tests/ci/test_old_name.py")


def _git(*args: str) -> list[str]:
    out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout
    return [p for p in out.splitlines() if not p.startswith(EXEMPT)]


def test_no_tracked_path_names_the_old_name():
    assert [p for p in _git("ls-files") if OLD.search(p)] == []


def test_no_tracked_file_names_the_old_name():
    assert _git("grep", "-I", "-l", "-i", "-E", "zbui|zbsim") == []
