# SPDX-License-Identifier: Apache-2.0
"""`.github/check-attested` and `.github/attest-by-hand` against a fake `gh`.

docs/adr/0019-local-suite-attested-before-merge.md, Threat model and Acceptance. The fake
answers only the `gh api` reads the scripts make, applies `--jq` with jq as gh does, and fails
any other call, so a write (a status post, a clone through gh's credentials) fails the test.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = "owner/zbui"
MERGE, HEAD, BASE = "m" * 40, "h" * 40, "b" * 40

FAKE_GH = r"""#!/usr/bin/env bash
set -euo pipefail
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

    def run(script: str, *args: str, api: dict) -> subprocess.CompletedProcess[str]:
        answers.write_text(json.dumps(api))
        env = {
            **os.environ,
            "PATH": f"{bin_dir}:{os.environ['PATH']}",
            "FAKE_GH_ANSWERS": str(answers),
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
    r = gh("check-attested", REPO, MERGE, api=merge_api([status("success", "owner")]))
    assert r.returncode == 0, r.stderr
    assert "merges" in r.stdout


def test_check_attested_reads_the_newest_local_suite_status(gh):
    # The API lists statuses newest first.
    api = merge_api(
        [
            status("success", "someone", context="other"),
            status("failure", "owner"),
            status("success", "owner"),
        ]
    )
    r = gh("check-attested", REPO, MERGE, api=api)
    assert r.returncode == 1
    assert "local-suite failure, not success" in r.stderr


@pytest.mark.parametrize(
    ("api", "message"),
    [
        (
            {f"repos/{REPO}/commits/{MERGE}": commit("t1", BASE)},
            "has 1 parents, not 2",
        ),
        (merge_api([status("success", "owner")], head_tree="t2"), "tree is not its head"),
        (merge_api([]), "local-suite none, not success"),
        (merge_api([status("failure", "owner")]), "local-suite failure, not success"),
        (
            merge_api([status("success", "mallory")]),
            "posted by mallory, not the repository's owner owner",
        ),
        ({}, "Not Found"),
    ],
    ids=["one-parent", "tree-differs", "no-status", "failure", "other-poster", "api-error"],
)
def test_check_attested_refuses(gh, api, message):
    r = gh("check-attested", REPO, MERGE, api=api)
    assert r.returncode != 0
    assert message in r.stderr


def pr_api(
    *,
    head_repo: str = REPO,
    authors: list = ("owner", "dependabot[bot]"),
    behind=0,
    viewer="owner",
    last_sha=HEAD,
):
    shas = ["c" * 40] * (len(authors) - 1) + [last_sha]
    return {
        "user": {"login": viewer},
        f"repos/{REPO}/pulls/7": {
            "head": {"sha": HEAD, "repo": {"full_name": head_repo}},
            "base": {"ref": "main"},
        },
        f"repos/{REPO}/pulls/7/commits": [
            {"sha": sha, "author": None if a is None else {"login": a}}
            for sha, a in zip(shas, authors, strict=True)
        ],
        f"repos/{REPO}/compare/main...{HEAD}": {"behind_by": behind},
    }


@pytest.mark.parametrize(
    ("api", "message"),
    [
        (pr_api(authors=["owner", "mallory"]), "commits by mallory"),
        (pr_api(authors=["dependabot[bot]", None]), "commits by none"),
        (pr_api(head_repo="mallory/zbui"), "head branch is in mallory/zbui"),
        (pr_api(behind=2), "2 commits behind main"),
        (pr_api(viewer="other"), "logged in as other, not the repository's owner owner"),
        (pr_api(last_sha="d" * 40), "does not end at the head"),
    ],
    ids=["stranger", "no-login", "fork", "behind", "not-owner", "list-moved"],
)
def test_attest_by_hand_refuses_before_cloning(gh, api, message):
    r = gh("attest-by-hand", REPO, "7", api=api)
    assert r.returncode == 1
    assert message in r.stderr
    assert not list((ROOT / ".tmp").glob("attest-7.*"))


FAKE_DOCKER = r"""#!/usr/bin/env bash
set -euo pipefail
[[ "$*" == "ps --filter label=com.docker.compose.project=zbui-e2e --format {{.Ports}}" ]] ||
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
        ["bash", str(ROOT / "tests" / "e2e" / "loopback-only"), "zbui-e2e"],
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


def test_attest_by_hand_fetches_the_head_sha_it_checked(gh, tmp_path: Path):
    """It fetches the SHA it read, not the branch, so a later push is not what it attests."""
    log = tmp_path / "git.log"
    fake_git = tmp_path / "bin" / "git"
    fake_git.parent.mkdir(exist_ok=True)
    # Records each call and fails the fetch, so nothing is cloned, run or posted.
    fake_git.write_text(
        '#!/usr/bin/env bash\necho "$*" >> "$FAKE_GIT_LOG"\n[[ " $* " != *" fetch "* ]]\n'
    )
    fake_git.chmod(0o755)
    os.environ["FAKE_GIT_LOG"] = str(log)
    try:
        r = gh("attest-by-hand", REPO, "7", api=pr_api())
    finally:
        del os.environ["FAKE_GIT_LOG"]
    assert r.returncode != 0
    fetch = [line for line in log.read_text().splitlines() if " fetch " in f" {line} "]
    assert len(fetch) == 1
    assert fetch[0].split()[-1] == HEAD
    assert "--depth 1" in fetch[0]
    assert not list((ROOT / ".tmp").glob("attest-7.*"))
