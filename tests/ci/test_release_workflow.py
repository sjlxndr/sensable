# SPDX-License-Identifier: Apache-2.0
"""`.github/workflows/release.yml` (docs/specs/release-images.md, criterion 3, and the Threat
model's refusals 1 to 4).

The workflow runs only on GitHub, on a pushed tag, so these read the file rather than run it:
what is checked is what it grants and wires, which is the property the refusals name. PyYAML
reads the `on:` key as `True`. The SHA pins are checked on the text, since a comment carries the
version beside each.
"""

from __future__ import annotations

import fnmatch
import re
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
IMAGE = "ghcr.io/sjlxndr/sensable"


def load(text: str | None = None) -> dict[str, Any]:
    return yaml.safe_load(WORKFLOW.read_text() if text is None else text)


def steps(job: dict[str, Any]) -> list[dict[str, Any]]:
    return job["steps"]


def uses(step: dict[str, Any], action: str) -> bool:
    return step.get("uses", "").split("@", 1)[0] == action


def jobs_using(wf: dict[str, Any], action: str) -> list[str]:
    return [n for n, j in wf["jobs"].items() if any(uses(s, action) for s in steps(j))]


def the_step(job: dict[str, Any], action: str) -> dict[str, Any]:
    found = [s for s in steps(job) if uses(s, action)]
    assert len(found) == 1, found
    return found[0]


@pytest.fixture
def wf() -> dict[str, Any]:
    return load()


def check_job(wf: dict[str, Any]) -> str:
    return next(n for n, j in wf["jobs"].items() if "release-check" in str(j))


def build_job(wf: dict[str, Any]) -> str:
    (name,) = jobs_using(wf, "docker/build-push-action")
    return name


def join_job(wf: dict[str, Any]) -> str:
    (name,) = jobs_using(wf, "actions/attest-build-provenance")
    return name


# ---- refusal 1 ----
def test_only_a_pushed_tag_triggers_it(wf: dict[str, Any]) -> None:
    assert list(wf[True]) == ["push"]
    push = wf[True]["push"]
    assert list(push) == ["tags"]
    assert push["tags"] == ["v*"]


# ---- refusal 2 ----
def test_the_workflow_grants_nothing_by_default(wf: dict[str, Any]) -> None:
    assert wf["permissions"] == {}


def test_each_job_holds_only_what_it_needs(wf: dict[str, Any]) -> None:
    expected = {
        check_job(wf): {"contents": "read", "statuses": "read"},
        build_job(wf): {"contents": "read", "packages": "write"},
        join_job(wf): {"packages": "write", "id-token": "write", "attestations": "write"},
    }
    assert set(wf["jobs"]) == set(expected)
    for name, perms in expected.items():
        assert wf["jobs"][name]["permissions"] == perms, name


def test_every_checkout_drops_its_credentials_and_takes_the_pushed_commit(
    wf: dict[str, Any],
) -> None:
    checkouts = [s for j in wf["jobs"].values() for s in steps(j) if uses(s, "actions/checkout")]
    assert checkouts
    for s in checkouts:
        assert s["with"]["persist-credentials"] is False, s
        assert s["with"]["ref"] == "${{ github.sha }}", s


# ---- refusal 3 ----
def test_every_action_is_pinned_by_a_full_sha() -> None:
    lines = [ln for ln in WORKFLOW.read_text().splitlines() if re.match(r"\s*-?\s*uses:", ln)]
    assert lines
    for ln in lines:
        assert re.search(r"uses: [\w./-]+@[0-9a-f]{40} # v\d", ln), ln


# ---- refusal 4 ----
def test_no_expression_is_spliced_into_a_script(wf: dict[str, Any]) -> None:
    runs = [s["run"] for j in wf["jobs"].values() for s in steps(j) if "run" in s]
    assert runs
    for r in runs:
        assert "${{" not in r, r


# ---- Behavior 1 and refusal 5: the order, and the runners ----
def test_the_builds_wait_for_the_check_and_the_join_for_the_builds(wf: dict[str, Any]) -> None:
    jobs = wf["jobs"]
    assert jobs[build_job(wf)]["needs"] == check_job(wf)
    assert sorted(jobs[join_job(wf)]["needs"]) == sorted([check_job(wf), build_job(wf)])


def test_the_check_runs_release_check_with_the_attesting_login(wf: dict[str, Any]) -> None:
    job = wf["jobs"][check_job(wf)]
    (step,) = [s for s in steps(job) if "release-check" in s.get("run", "")]
    assert step["run"].split() == [
        ".github/release-check",
        '"$GITHUB_REF_NAME"',
        '"$GITHUB_SHA"',
        '"$GITHUB_REPOSITORY"',
        '"$ATTESTED_BY"',
        ">>",
        '"$GITHUB_OUTPUT"',
    ]
    assert step["env"]["ATTESTED_BY"] == "${{ vars.ATTESTED_BY }}"
    assert step["env"]["GH_TOKEN"] == "${{ github.token }}"  # noqa: S105 (the expression, not a secret)
    assert job["outputs"]["version"] == f"${{{{ steps.{step['id']}.outputs.version }}}}"


def test_amd64_and_arm64_build_on_native_runners(wf: dict[str, Any]) -> None:
    job = wf["jobs"][build_job(wf)]
    legs = job["strategy"]["matrix"]["include"]
    assert sorted((leg["platform"], leg["runner"]) for leg in legs) == [
        ("linux/amd64", "ubuntu-24.04"),
        ("linux/arm64", "ubuntu-24.04-arm"),
    ]
    assert job["runs-on"] == "${{ matrix.runner }}"


# ---- Behavior 2 ----
def test_the_build_passes_the_version_ref_revision_and_source(wf: dict[str, Any]) -> None:
    step = the_step(wf["jobs"][build_job(wf)], "docker/build-push-action")
    w = step["with"]
    assert w["context"] == "."
    assert w["file"] == "app/Dockerfile"
    assert w["platforms"] == "${{ matrix.platform }}"
    args = dict(line.split("=", 1) for line in w["build-args"].splitlines() if line)
    assert args == {
        "VERSION": "${{ needs.check.outputs.version }}",
        "SENSABLE_BUILD_REF": "${{ github.ref_name }}",
        "REVISION": "${{ github.sha }}",
        "SOURCE": "https://github.com/sjlxndr/sensable",
    }


# ---- Behavior 1: the only tag ----
def test_the_legs_push_by_digest_and_only_the_join_tags(wf: dict[str, Any]) -> None:
    w = the_step(wf["jobs"][build_job(wf)], "docker/build-push-action")["with"]
    assert "tags" not in w
    assert (
        w["outputs"] == f"type=image,name={IMAGE},push-by-digest=true,name-canonical=true,push=true"
    )
    join = wf["jobs"][join_job(wf)]
    tagged = [s for s in steps(join) if "imagetools create" in s.get("run", "")]
    (step,) = tagged
    assert re.findall(r"-t \S+", step["run"]) == ['-t "$IMAGE:$VERSION"']
    assert step["env"]["IMAGE"] == IMAGE
    assert step["env"]["VERSION"] == "${{ needs.check.outputs.version }}"


# ---- Behavior 3 ----
def test_the_join_attests_provenance_in_the_registry(wf: dict[str, Any]) -> None:
    step = the_step(wf["jobs"][join_job(wf)], "actions/attest-build-provenance")
    assert step["with"]["subject-name"] == IMAGE
    assert step["with"]["push-to-registry"] is True
    assert step["with"]["subject-digest"].startswith("${{ steps.")


def test_the_join_stops_on_a_failed_step(wf: dict[str, Any]) -> None:
    # A failed inspect inside the digest's `$( | jq)` must stop the step, not hand the attest
    # step an empty digest.
    join = wf["jobs"][join_job(wf)]
    tag = next(s for s in steps(join) if "imagetools create" in s.get("run", ""))
    assert tag["shell"] == "bash"
    assert tag["run"].splitlines()[0] == "set -euo pipefail"


def test_the_digests_pass_from_the_legs_to_the_join(wf: dict[str, Any]) -> None:
    # The legs' artifacts carry the digests the join tags: the upload's name matches the
    # download's pattern, and both ends use the same directory.
    build, join = wf["jobs"][build_job(wf)], wf["jobs"][join_job(wf)]
    up = the_step(build, "actions/upload-artifact")["with"]
    down = the_step(join, "actions/download-artifact")["with"]
    # One artifact per leg, or the second upload collides with the first.
    assert "${{ strategy.job-index }}" in up["name"]
    assert fnmatch.fnmatch(up["name"], down["pattern"])
    assert down["merge-multiple"] is True
    assert up["path"] == "${{ runner.temp }}/digests/*"
    assert down["path"] == "${{ runner.temp }}/digests"
    record = next(s for s in steps(build) if "digests" in s.get("run", ""))
    assert '"$RUNNER_TEMP/digests/' in record["run"]
    tag = next(s for s in steps(join) if "imagetools create" in s.get("run", ""))
    assert '"$RUNNER_TEMP"/digests/*' in tag["run"]


# ---- the tests above can fail ----
MUTATIONS = [
    (
        "name: digest-${{ strategy.job-index }}",
        "name: digest-fixed",
        test_the_digests_pass_from_the_legs_to_the_join,
    ),
    ("pattern: digest-*", "pattern: digests-*", test_the_digests_pass_from_the_legs_to_the_join),
    (
        "merge-multiple: true",
        "merge-multiple: false",
        test_the_digests_pass_from_the_legs_to_the_join,
    ),
    ("set -euo pipefail\n", "set -eu\n", test_the_join_stops_on_a_failed_step),
    ('tags: ["v*"]', 'tags: ["v*"]\n  pull_request:', test_only_a_pushed_tag_triggers_it),
    (
        "permissions: {}",
        "permissions: { contents: read }",
        test_the_workflow_grants_nothing_by_default,
    ),
    ("statuses: read", "statuses: write", test_each_job_holds_only_what_it_needs),
    (
        "persist-credentials: false",
        "persist-credentials: true",
        test_every_checkout_drops_its_credentials_and_takes_the_pushed_commit,
    ),
    (
        "ref: ${{ github.sha }}",
        "ref: ${{ github.ref }}",
        test_every_checkout_drops_its_credentials_and_takes_the_pushed_commit,
    ),
    (
        "runner: ubuntu-24.04-arm",
        "runner: ubuntu-24.04",
        test_amd64_and_arm64_build_on_native_runners,
    ),
    (
        "SOURCE=https://github.com/sjlxndr/sensable",
        "SOURCE=https://github.com/",
        test_the_build_passes_the_version_ref_revision_and_source,
    ),
    (
        "push-to-registry: true",
        "push-to-registry: false",
        test_the_join_attests_provenance_in_the_registry,
    ),
    (
        "needs: check\n",
        "needs: []\n",
        test_the_builds_wait_for_the_check_and_the_join_for_the_builds,
    ),
]


@pytest.mark.parametrize(("old", "new", "test"), MUTATIONS, ids=[m[1][:30] for m in MUTATIONS])
def test_each_property_test_fails_on_a_mutated_copy(old: str, new: str, test: Any) -> None:
    text = WORKFLOW.read_text()
    assert text.count(old) >= 1, old
    mutated = load(text.replace(old, new, 1))
    with pytest.raises(AssertionError):
        test(mutated)


def test_the_pin_test_fails_on_a_tag_reference(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    text = WORKFLOW.read_text()
    mutated = re.sub(r"(uses: actions/checkout)@[0-9a-f]{40}", r"\1@v7", text, count=1)
    assert mutated != text
    copy = tmp_path / "release.yml"
    copy.write_text(mutated)
    monkeypatch.setattr(sys.modules[__name__], "WORKFLOW", copy)
    with pytest.raises(AssertionError):
        test_every_action_is_pinned_by_a_full_sha()


def test_the_splice_test_fails_on_an_expression_in_a_script() -> None:
    wf = load()
    job = wf["jobs"][check_job(wf)]
    step = next(s for s in steps(job) if "run" in s)
    step["run"] += "\necho ${{ github.ref_name }}"
    with pytest.raises(AssertionError):
        test_no_expression_is_spliced_into_a_script(wf)
