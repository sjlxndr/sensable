# SPDX-License-Identifier: Apache-2.0
"""Every tracked file but the exempt ones carries the SPDX line in its first lines (AGENTS.md,
Repo rules; CONTRIBUTING.md). The property is textual, so the test reads the files.

Exempt: Markdown (documentation, not source), JSON (no comment syntax), PNG and ICO images, and
LICENSE and NOTICE, which are the license texts themselves. Any other file, a binary one
included, is listed as missing until it is exempted here and in CONTRIBUTING."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINE = "SPDX-License-Identifier: Apache-2.0"
HEAD_LINES = 5
EXEMPT_SUFFIXES = {".md", ".json", ".png", ".ico"}
EXEMPT_NAMES = {"LICENSE", "NOTICE"}


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, text=True, check=True
    ).stdout
    return [f for f in out.split("\0") if f]


def _exempt(path: str) -> bool:
    p = Path(path)
    return p.suffix in EXEMPT_SUFFIXES or p.name in EXEMPT_NAMES


def _has_line(path: Path) -> bool:
    head = path.read_bytes().decode("utf-8", errors="replace").splitlines()[:HEAD_LINES]
    return any(LINE in line for line in head)


def test_every_tracked_file_carries_the_spdx_line() -> None:
    missing = [f for f in _tracked() if not _exempt(f) and not _has_line(ROOT / f)]
    assert missing == []
