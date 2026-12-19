# SPDX-License-Identifier: Apache-2.0
"""`.github/scan-verdict` on Grype-shaped reports (docs/specs/release-image-scan.md, criteria 1
to 3).

Each test writes a report in the shape Grype 0.124.0's JSON output has, runs the script on it,
and reads its exit status and the Markdown summary it prints.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scan-verdict"


def match(
    vid: str = "CVE-2026-0001",
    severity: str = "High",
    state: str = "not-fixed",
    versions: list[str] | None = None,
    name: str = "libexample",
    version: str = "1.0-1",
) -> dict:
    return {
        "vulnerability": {
            "id": vid,
            "severity": severity,
            "fix": {"state": state, "versions": versions or []},
        },
        "artifact": {"name": name, "version": version, "type": "deb"},
    }


def run(tmp_path: Path, report: object, *, raw: str | None = None) -> subprocess.CompletedProcess:
    path = tmp_path / "report.json"
    path.write_text(raw if raw is not None else json.dumps(report))
    return subprocess.run(
        [sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True, check=False
    )


@pytest.mark.parametrize("severity", ["High", "Critical"])
def test_a_fixable_high_or_critical_fails(tmp_path: Path, severity: str) -> None:
    report = {"matches": [match(severity=severity, state="fixed", versions=["1.0-2"])]}
    result = run(tmp_path, report)
    assert result.returncode != 0


@pytest.mark.parametrize("state", ["not-fixed", "wont-fix", "unknown"])
def test_an_unfixable_high_or_critical_passes(tmp_path: Path, state: str) -> None:
    report = {"matches": [match(severity="Critical", state=state), match(state=state)]}
    result = run(tmp_path, report)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("severity", ["Negligible", "Low", "Medium", "Unknown"])
def test_a_fixable_lower_severity_passes(tmp_path: Path, severity: str) -> None:
    report = {"matches": [match(severity=severity, state="fixed", versions=["3.16.0"])]}
    result = run(tmp_path, report)
    assert result.returncode == 0, result.stderr


def test_a_clean_report_passes(tmp_path: Path) -> None:
    result = run(tmp_path, {"matches": []})
    assert result.returncode == 0, result.stderr


def test_a_missing_report_fails(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), str(tmp_path / "absent.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "absent.json" in result.stderr


def test_a_report_that_is_not_json_fails(tmp_path: Path) -> None:
    result = run(tmp_path, None, raw="Grype: failed to fetch the database\n")
    assert result.returncode != 0
    assert "JSON" in result.stderr


@pytest.mark.parametrize("report", [{}, {"matches": None}, {"matches": {}}, []])
def test_a_report_without_a_matches_list_fails(tmp_path: Path, report: object) -> None:
    result = run(tmp_path, report)
    assert result.returncode != 0
    assert "matches" in result.stderr


FIELDS = [
    ("vulnerability", "id"),
    ("vulnerability", "severity"),
    ("vulnerability", "fix"),
    ("vulnerability", "fix", "state"),
    ("vulnerability", "fix", "versions"),
    ("artifact", "name"),
    ("artifact", "version"),
    ("vulnerability",),
    ("artifact",),
]


@pytest.mark.parametrize("field", FIELDS, ids=[".".join(f) for f in FIELDS])
def test_a_match_missing_a_field_fails(tmp_path: Path, field: tuple[str, ...]) -> None:
    m = match(severity="Low")
    parent = m
    for key in field[:-1]:
        parent = parent[key]
    del parent[field[-1]]
    result = run(tmp_path, {"matches": [match(), m]})
    assert result.returncode != 0
    assert field[-1] in result.stderr


@pytest.mark.parametrize("versions", [None, "1.0-2", {}, [1]])
def test_fixed_versions_that_are_not_a_list_fail(tmp_path: Path, versions: object) -> None:
    m = match(severity="High", state="fixed")
    m["vulnerability"]["fix"]["versions"] = versions
    result = run(tmp_path, {"matches": [m]})
    assert result.returncode != 0
    assert "versions" in result.stderr
    assert "Traceback" not in result.stderr


def test_a_refused_report_is_named_in_the_summary_too(tmp_path: Path) -> None:
    result = run(tmp_path, {"results": []})
    assert result.returncode != 0
    assert "matches" in result.stdout


@pytest.mark.parametrize("severity", ["high", "Severe", ""])
def test_a_severity_outside_grypes_set_fails(tmp_path: Path, severity: str) -> None:
    result = run(tmp_path, {"matches": [match(severity=severity)]})
    assert result.returncode != 0
    assert "severity" in result.stderr


@pytest.mark.parametrize("state", ["patched", "Fixed", ""])
def test_a_fix_state_outside_grypes_set_fails(tmp_path: Path, state: str) -> None:
    result = run(tmp_path, {"matches": [match(state=state)]})
    assert result.returncode != 0
    assert "state" in result.stderr


def test_the_summary_counts_by_severity_with_and_without_a_fix(tmp_path: Path) -> None:
    report = {
        "matches": [
            match("CVE-1", "Critical", "not-fixed"),
            match("CVE-2", "High", "not-fixed"),
            match("CVE-3", "High", "wont-fix"),
            match("CVE-4", "Medium", "fixed", ["2"]),
            match("CVE-5", "Medium", "not-fixed"),
            match("CVE-6", "Low", "fixed", ["2"]),
        ]
    }
    result = run(tmp_path, report)
    assert result.returncode == 0, result.stderr
    rows = {
        line.split("|")[1].strip(): [cell.strip() for cell in line.split("|")[2:-1]]
        for line in result.stdout.splitlines()
        if line.startswith("| ")
        and line.split("|")[1].strip()
        in {"Critical", "High", "Medium", "Low", "Negligible", "Unknown"}
    }
    assert rows["Critical"] == ["0", "1"]
    assert rows["High"] == ["0", "2"]
    assert rows["Medium"] == ["1", "1"]
    assert rows["Low"] == ["1", "0"]
    assert rows["Negligible"] == ["0", "0"]
    assert rows["Unknown"] == ["0", "0"]


def test_the_summary_lists_each_failing_match_and_no_passing_one(tmp_path: Path) -> None:
    report = {
        "matches": [
            match("CVE-2026-1111", "High", "fixed", ["2.0-1", "2.1-1"], "libfail", "1.9-3"),
            match("CVE-2026-2222", "Critical", "fixed", ["4.2"], "otherfail", "4.1"),
            match("CVE-2026-3333", "High", "not-fixed", [], "libpass", "1.0"),
            match("CVE-2026-4444", "Medium", "fixed", ["5"], "medpass", "4"),
        ]
    }
    result = run(tmp_path, report)
    assert result.returncode != 0
    out = result.stdout
    row = next(line for line in out.splitlines() if "CVE-2026-1111" in line)
    for cell in ("High", "libfail", "1.9-3", "2.0-1", "2.1-1"):
        assert cell in row
    row = next(line for line in out.splitlines() if "CVE-2026-2222" in line)
    for cell in ("Critical", "otherfail", "4.1", "4.2"):
        assert cell in row
    assert "CVE-2026-3333" not in out
    assert "CVE-2026-4444" not in out
    assert "libpass" not in out


def test_a_passing_summary_lists_no_match(tmp_path: Path) -> None:
    report = {"matches": [match("CVE-2026-5555", "High", "not-fixed")]}
    result = run(tmp_path, report)
    assert result.returncode == 0, result.stderr
    assert "CVE-2026-5555" not in result.stdout
