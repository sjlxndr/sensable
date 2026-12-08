# SPDX-License-Identifier: Apache-2.0
"""No tracked file outside docs/ and CHANGELOG.md names the project's old name, in its path or
its content. The property is textual: the rename is complete when the name appears nowhere.
A path to a file under docs/ is exempt wherever it is cited, since records keep their file names.
Spec: docs/specs/transports.md, Phase 0, In scope item 1."""

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD = re.compile(r"zbui|zbsim", re.IGNORECASE)
DOCS_PATH = re.compile(r"docs/[\w./-]+")
EXEMPT = ("docs/", "CHANGELOG.md", "tests/ci/test_old_name.py")


def _uncited(line: str) -> str:
    """The line without the paths to existing files under docs/ that it cites."""

    def drop(m: re.Match[str]) -> str:
        return "" if (ROOT / m.group(0).rstrip(".")).is_file() else m.group(0)

    return DOCS_PATH.sub(drop, line)


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines() if not p.startswith(EXEMPT)]


def test_no_tracked_path_names_the_old_name():
    assert [p for p in _tracked() if OLD.search(p)] == []


def test_no_tracked_file_names_the_old_name():
    hits = []
    for rel in _tracked():
        path = ROOT / rel
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_text()
        except UnicodeDecodeError:
            continue
        hits += [
            f"{rel}:{n}"
            for n, line in enumerate(text.splitlines(), 1)
            if OLD.search(_uncited(line))
        ]
    assert hits == []


def test_a_cited_record_is_exempt_and_anything_else_is_not():
    assert not OLD.search(_uncited("see docs/specs/users-in-zbui.md."))
    assert OLD.search(_uncited("see docs/specs/users-in-zbui.md and ./zbui up"))
    assert OLD.search(_uncited("see docs/specs/no-such-zbui-record.md"))
