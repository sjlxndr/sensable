# SPDX-License-Identifier: Apache-2.0
"""`.github/release-check` against a fake `gh` (docs/specs/release-images.md, criteria 1 and 2).

Each test runs a copy of the script in a scratch tree holding the real `check-attested`, a
`local-suite` for it to find, and an `app/pyproject.toml` with the version under test. The fake
answers the compare and the commit and status reads `check-attested` makes, and fails any other
call, as `tests/ci/test_attestation_scripts.py`'s does.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = "owner/sensable"
LOGIN = "attester"
MERGE, HEAD, BASE = "m" * 40, "h" * 40, "b" * 40

FAKE_GH = r"""#!/usr/bin/env bash
set -euo pipefail
echo "$*" >> "$FAKE_GH_LOG"
[[ "$1" == api ]] || { echo "fake gh: unexpected call: $*" >&2; exit 97; }
shift
path="" jq_filter="."
while (($#)); do
  case "$1" in
    --jq) jq_filter="$2"; shift 2 ;;
    -*) echo "fake gh: unexpected flag $1" >&2; exit 97 ;;
    *) path="$1"; shift ;;
  esac
done
answer="$(jq -c --arg p "$path" '.[$p] // empty' "$FAKE_GH_ANSWERS")"
if [[ -z "$answer" ]]; then
  echo "gh: Not Found (HTTP 404) for $path" >&2
  exit 1
fi
jq -r "$jq_filter" <<<"$answer"
"""


def attested(state: str = "success") -> dict:
    return {
        f"repos/{REPO}/commits/{MERGE}": {
            "commit": {"tree": {"sha": "t1"}},
            "parents": [{"sha": BASE}, {"sha": HEAD}],
        },
        f"repos/{REPO}/commits/{HEAD}": {
            "commit": {"tree": {"sha": "t1"}},
            "parents": [{"sha": BASE}],
        },
        f"repos/{REPO}/commits/{HEAD}/statuses?per_page=100": [
            {"context": "local-suite", "state": state, "creator": {"login": LOGIN}}
        ],
    }


def api(compare: str | None = "behind", state: str = "success") -> dict:
    answers = attested(state)
    if compare is not None:
        answers[f"repos/{REPO}/compare/main...{MERGE}"] = {"status": compare}
    return answers


@pytest.fixture
def check(tmp_path: Path):
    tree = tmp_path / "tree"
    (tree / ".github").mkdir(parents=True)
    (tree / "app").mkdir()
    for name in ("release-check", "check-attested", "local-suite"):
        shutil.copy2(ROOT / ".github" / name, tree / ".github" / name)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    answers = tmp_path / "answers.json"
    log = tmp_path / "gh.log"
    log.touch()

    def run(
        tag: str, *, version: str = "0.2.0", answers_: dict | None = None
    ) -> subprocess.CompletedProcess[str]:
        (tree / "app" / "pyproject.toml").write_text(
            f'[project]\nname = "sensable"\nversion = "{version}"\n'
        )
        answers.write_text(json.dumps(api() if answers_ is None else answers_))
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_GH_ANSWERS": str(answers),
            "FAKE_GH_LOG": str(log),
        }
        return subprocess.run(
            ["bash", str(tree / ".github" / "release-check"), tag, MERGE, REPO, LOGIN],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    run.log = log  # type: ignore[attr-defined]
    return run


# ---- criterion 1 ----
@pytest.mark.parametrize("compare", ["identical", "behind"])
def test_a_release_tag_on_an_attested_commit_on_main_passes(check, compare: str) -> None:
    r = check("v0.2.0", answers_=api(compare))
    assert r.returncode == 0, r.stderr
    assert r.stdout == "version=0.2.0\n"


def test_a_pre_release_tag_passes_with_its_suffix(check) -> None:
    r = check("v0.2.0-rc.1")
    assert r.returncode == 0, r.stderr
    assert r.stdout == "version=0.2.0-rc.1\n"


@pytest.mark.parametrize("tag", ["v1.10.0-alpha-2.x.0", "v0.2.0-0", "v10.20.30-rc.1.a-b"])
def test_other_valid_pre_releases_pass(check, tag: str) -> None:
    r = check(tag, version=tag[1:].split("-", 1)[0])
    assert r.returncode == 0, r.stderr
    assert r.stdout == f"version={tag[1:]}\n"


# ---- criterion 2: the tag ----
@pytest.mark.parametrize(
    "tag",
    [
        "0.2.0",  # no v
        "v0.2.0.1",  # a fourth number
        "v0.2",  # too few
        "v00.2.0",
        "v0.02.0",
        "v0.2.00",  # leading zeros in the version
        "v0.2.0-",  # empty pre-release
        "v0.2.0-rc..1",  # empty identifier
        "v0.2.0-rc_1",  # a character outside the set
        "v0.2.0-rc.01",  # a numeric identifier with a leading zero
        "v0.2.0+build",  # build metadata
        "v0.2.0-rc.1+build",
        "v0.2.0 ",
        "xv0.2.0",
        "v0.2.0x",
        "refs/tags/v0.2.0",
        "v0.2.0\n",
        "",
    ],
)
def test_a_tag_that_is_not_a_release_is_refused(check, tag: str) -> None:
    r = check(tag)
    assert r.returncode != 0
    assert r.stdout == ""
    assert "not a release tag" in r.stderr, r.stderr
    # Refused before asking GitHub anything.
    assert check.log.read_text() == ""


# ---- criterion 2: the version ----
@pytest.mark.parametrize("version", ["0.1.0", "0.2.1", "0.2.0rc1", "0.2"])
def test_a_tag_whose_version_is_not_pyprojects_is_refused(check, version: str) -> None:
    r = check("v0.2.0-rc.1", version=version)
    assert r.returncode != 0
    assert r.stdout == ""
    assert f"app/pyproject.toml's version is {version}, not 0.2.0" in r.stderr, r.stderr


# ---- criterion 2: on main ----
@pytest.mark.parametrize("compare", ["ahead", "diverged"])
def test_a_commit_not_on_main_is_refused(check, compare: str) -> None:
    r = check("v0.2.0", answers_=api(compare))
    assert r.returncode != 0
    assert r.stdout == ""
    assert f"{MERGE} is not on main (compare: {compare})" in r.stderr, r.stderr


def test_a_failed_compare_is_refused(check) -> None:
    r = check("v0.2.0", answers_=api(compare=None))
    assert r.returncode != 0
    assert r.stdout == ""
    assert "Not Found" in r.stderr, r.stderr


# ---- criterion 2: attested ----
@pytest.mark.parametrize("state", ["failure", "pending"])
def test_a_commit_the_local_suite_did_not_attest_is_refused(check, state: str) -> None:
    r = check("v0.2.0", answers_=api(state=state))
    assert r.returncode != 0
    assert r.stdout == ""
    assert f"carries local-suite {state}, not success" in r.stderr, r.stderr


def test_a_commit_that_is_not_a_merge_is_refused(check) -> None:
    answers = api()
    answers[f"repos/{REPO}/commits/{MERGE}"]["parents"] = [{"sha": BASE}]
    r = check("v0.2.0", answers_=answers)
    assert r.returncode != 0
    assert r.stdout == ""
    assert "it is not a pull request's merge" in r.stderr, r.stderr
