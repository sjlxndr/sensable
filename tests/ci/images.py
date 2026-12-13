# SPDX-License-Identifier: Apache-2.0
"""The pulled images the tests run, read from where they are pinned, so a bump moves the tests
with it (docs/specs/locked-dependencies.md)."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def compose_image(service: str) -> str:
    """The image compose.yaml pins for one service."""
    return yaml.safe_load((ROOT / "compose.yaml").read_text())["services"][service]["image"]


def python_base() -> str:
    """The app image's runtime base, the Python image every Dockerfile here builds on."""
    m = re.search(r"^FROM (python:\S+)$", (ROOT / "app" / "Dockerfile").read_text(), re.M)
    assert m, "app/Dockerfile names no Python base"
    return m.group(1)
