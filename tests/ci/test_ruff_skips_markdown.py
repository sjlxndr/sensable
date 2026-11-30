# SPDX-License-Identifier: Apache-2.0
"""`ruff format` formats Python blocks inside Markdown unless told not to, and a docs-only head
runs no lint (`.github/docs-only`), so every ruff configuration in the repo excludes `*.md`.
Spec: docs/adr/0019-local-suite-attested-before-merge.md, In scope item 6."""

import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = ("ruff.toml", "app/pyproject.toml", "simulator/pyproject.toml")
UNFORMATTED = "# Example\n\n```python\nx   =  1\n```\n"


def test_ruff_format_passes_over_unformatted_python_in_markdown(tmp_path: Path):
    for config in CONFIGS:
        target = tmp_path / config
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / config, target)
        (target.parent / "example.md").write_text(UNFORMATTED)
    r = subprocess.run(
        [sys.executable, "-m", "ruff", "format", "--check", "."],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert r.returncode == 0, r.stdout + r.stderr
