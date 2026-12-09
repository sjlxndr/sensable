# SPDX-License-Identifier: Apache-2.0
"""Role resolution for blue/green (docs/specs/blue-green-standup.md, acceptance criterion 1)."""

from __future__ import annotations

from pathlib import Path

from sensable.deploy import (
    VALID_COLORS,
    blue_green_enabled,
    desired_active,
    is_active,
    is_color_active,
    read_active_color,
)


def test_valid_colors() -> None:
    assert VALID_COLORS == ("blue", "green")


def test_desired_active_reads_a_valid_color() -> None:
    assert desired_active("blue") == "blue"
    assert desired_active("green\n") == "green"
    assert desired_active("  blue  ") == "blue"


def test_desired_active_is_none_when_missing_empty_or_unrecognized() -> None:
    # A missing, empty or unrecognized value leaves nobody active: the safe failure.
    assert desired_active(None) is None
    assert desired_active("") is None
    assert desired_active("   ") is None
    assert desired_active("purple") is None


def test_is_active_matches_color_to_file() -> None:
    assert is_active("blue", "blue") is True
    assert is_active("green", "green") is True


def test_is_active_false_when_color_differs() -> None:
    assert is_active("green", "blue") is False
    assert is_active("blue", "green") is False


def test_is_active_false_when_file_missing_or_invalid() -> None:
    assert is_active("blue", None) is False
    assert is_active("blue", "") is False
    assert is_active("blue", "purple") is False


def test_is_active_false_when_my_color_invalid() -> None:
    assert is_active("purple", "purple") is False
    assert is_active("", "blue") is False


def test_blue_green_off_when_no_color() -> None:
    assert blue_green_enabled(None) is False
    assert blue_green_enabled("blue") is True


def test_is_color_active_true_when_blue_green_off(tmp_path: Path) -> None:
    # No color set: always active, regardless of any file.
    assert is_color_active(None, tmp_path / "nope") is True


def test_is_color_active_reads_the_file(tmp_path: Path) -> None:
    f = tmp_path / "active_color"
    assert is_color_active("blue", f) is False  # missing file: nobody active
    f.write_text("blue\n")
    assert is_color_active("blue", f) is True
    assert is_color_active("green", f) is False
    f.write_text("purple")
    assert is_color_active("blue", f) is False


def test_read_active_color_missing(tmp_path: Path) -> None:
    assert read_active_color(tmp_path / "nope") is None
