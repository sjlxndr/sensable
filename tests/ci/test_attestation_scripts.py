# SPDX-License-Identifier: Apache-2.0
"""`.github/check-attested` against a fake `gh`, and `tests/e2e/loopback-only`.

docs/adr/0021-attestation-check-from-the-local-ci-template.md, Threat model and Acceptance. The
fake answers only the `gh api` reads the script makes, applies `--jq` with jq as gh does,
records each call it receives, and fails any other call.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = "owner/sensable"
# Not the owner named in REPO, so a check that read the login from REPO would fail.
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
    --paginate) shift ;;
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


@pytest.fixture
def gh(tmp_path: Path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "gh"
    fake.write_text(FAKE_GH)
    fake.chmod(0o755)
    answers = tmp_path / "answers.json"
    log = tmp_path / "gh.log"
    log.touch()

    def run(script: str, *args: str, api: dict) -> subprocess.CompletedProcess[str]:
        answers.write_text(json.dumps(api))
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_GH_ANSWERS": str(answers),
            "FAKE_GH_LOG": str(log),
        }
        return subprocess.run(
            ["bash", str(ROOT / ".github" / script), *args],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    return run


def commit(tree: str, *parents: str) -> dict:
    return {"commit": {"tree": {"sha": tree}}, "parents": [{"sha": p} for p in parents]}


def status(state: str, login: str, context: str = "local-suite") -> dict:
    return {"context": context, "state": state, "creator": {"login": login}}


def merge_api(statuses: list[dict], head_tree: str = "t1") -> dict:
    return {
        f"repos/{REPO}/commits/{MERGE}": commit("t1", BASE, HEAD),
        f"repos/{REPO}/commits/{HEAD}": commit(head_tree, BASE),
        f"repos/{REPO}/commits/{HEAD}/statuses?per_page=100": statuses,
    }


def test_check_attested_passes_an_attested_head_merged_unchanged(gh):
    r = gh("check-attested", REPO, MERGE, LOGIN, api=merge_api([status("success", LOGIN)]))
    assert r.returncode == 0, r.stderr
    assert "merges" in r.stdout


def test_check_attested_reads_the_newest_local_suite_status(gh):
    # The API lists statuses newest first.
    api = merge_api(
        [
            status("success", "someone", context="other"),
            status("failure", LOGIN),
            status("success", LOGIN),
        ]
    )
    r = gh("check-attested", REPO, MERGE, LOGIN, api=api)
    assert r.returncode == 1
    assert "local-suite failure, not success" in r.stderr


@pytest.mark.parametrize(
    ("api", "message"),
    [
        (
            {f"repos/{REPO}/commits/{MERGE}": commit("t1", BASE)},
            "has 1 parents, not 2",
        ),
        (merge_api([status("success", LOGIN)], head_tree="t2"), "tree is not its head"),
        (merge_api([]), "local-suite none, not success"),
        (merge_api([status("failure", LOGIN)]), "local-suite failure, not success"),
        (merge_api([status("success", "owner")]), "posted by owner, not attester"),
        ({}, "Not Found"),
    ],
    ids=["one-parent", "tree-differs", "no-status", "failure", "other-poster", "api-error"],
)
def test_check_attested_refuses(gh, api, message):
    r = gh("check-attested", REPO, MERGE, LOGIN, api=api)
    assert r.returncode != 0
    assert message in r.stderr


def test_check_attested_refuses_an_empty_login_before_any_read(gh, tmp_path: Path):
    """ADR-0021, Threat model 2: an unset ATTESTED_BY reaches the script as an empty login."""
    r = gh("check-attested", REPO, MERGE, "", api=merge_api([status("success", "")]))
    assert r.returncode == 1
    assert "ATTESTED_BY" in r.stderr
    assert (tmp_path / "gh.log").read_text() == ""


def test_check_attested_is_executable_in_git():
    """attested.yml runs the script directly, so a copy without the bit fails every merge.

    Asserted on git's index rather than by running it: the property is the mode git records.
    """
    r = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-s", ".github/check-attested"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert r.stdout.split()[0] == "100755"


FAKE_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == "ps --filter label=com.docker.compose.project=sensable-e2e --format {{.Ports}}" ]] ||
  { echo "fake docker: unexpected call: $*" >&2; exit 97; }
printf '%s\n' "$FAKE_DOCKER_PORTS"
"""


@pytest.mark.parametrize(
    ("ports", "exposed"),
    [
        ("127.0.0.1:49153->443/tcp\n127.0.0.1:9443->9443/tcp\n8000/tcp\n", None),
        ("", None),
        ("0.0.0.0:443->443/tcp, [::]:443->443/tcp\n127.0.0.1:9443->9443/tcp", "0.0.0.0:443"),
        ("127.0.0.1:9443->9443/tcp\n[::]:9443->9443/tcp", "[::]:9443"),
    ],
    ids=["loopback", "none", "all-interfaces", "ipv6-any"],
)
def test_e2e_stack_publishes_on_loopback_only(tmp_path: Path, ports: str, exposed: str | None):
    """docs/adr/0019-local-suite-attested-before-merge.md, Threat model 5: the check run.sh calls."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "docker").write_text(FAKE_DOCKER)
    (bin_dir / "docker").chmod(0o755)
    r = subprocess.run(
        ["bash", str(ROOT / "tests" / "e2e" / "loopback-only"), "sensable-e2e"],
        env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "FAKE_DOCKER_PORTS": ports},
        capture_output=True,
        text=True,
        check=False,
    )
    if exposed is None:
        assert r.returncode == 0, r.stderr
    else:
        assert r.returncode == 1
        assert exposed in r.stderr
