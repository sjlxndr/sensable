# Spec: scan the release image before it is tagged

Status: draft

Settles [#354](https://github.com/sjlxndr/sensable/issues/354), deferred from
[release-images.md](release-images.md) (PR #353). Extends the release workflow that spec
describes; [ADR-0035](../adr/0035-release-images-built-by-a-tag-workflow.md) records why it
exists.

**Audience:** whoever implements or reviews #354, and whoever cuts a release and reads why a
release run stopped. It says what is scanned, what stops a release, and where the findings go.

**Where the constraints conflict:**

* A release should not ship a vulnerability it could have avoided, yet the base image's Debian
  packages carry advisories with no fix: a scan of `ghcr.io/sjlxndr/sensable:0.2.0` with Grype
  0.124.0 (2026-12-19, amd64) matched 2 Critical and 61 High, every one without a fix, since
  `app/Dockerfile` already runs `apt-get full-upgrade`. Failing on those would stop every
  release on something no change here can fix. The release fails only on a High or Critical
  that has a fix (the owner's choice, 2026-12-19), and every finding is reported.
* The scanner is third-party code, and the build jobs hold a token that can publish
  (`packages: write`). Scanning there would hand that token to it. The scan runs in a job of its
  own that holds only read permissions (`contents: read`, `packages: read`).
* ADR-0019 runs every check on the owner's computer, not in GitHub Actions. This scan cannot
  run before the merge: it reads the image the release run built, which exists only in that
  run. Like the build, it runs only on a release tag.

## Problem

`release.yml` publishes `ghcr.io/sjlxndr/sensable:<version>` with nothing checking its OS
packages. The local suite audits the Python and npm locks before each merge (`pip-audit`,
`npm audit`), and the base images are pinned by digest, but nothing reads the Debian packages
the image ends up with. A Debian fix that the build did not pick up, or a vulnerable binary the
base image brings, would ship unnoticed.

## Behavior

1. **What is scanned.** After both build legs have pushed their image by digest, a `scan` job
   runs once per leg and scans that leg's image by its digest
   (`registry:ghcr.io/sjlxndr/sensable@sha256:<digest>`), never by a tag, so what is scanned
   is what `publish` joins. It reads the digest from the leg's `digest-<index>` artifact, as
   `publish` does, and checks out `.github` at the workflow's commit for the verdict script.
2. **The scanner.** `anchore/scan-action`, pinned by commit, with `fail-build: false`, so the
   action never decides, and its JSON report (`output-format: json`, every match, fixed or not).
   The Grype version is the one that commit of the action pins.
3. **The verdict.** `.github/scan-verdict REPORT` reads the Grype JSON report and:
   * prints a Markdown summary: a count of matches by severity, split into those with a fix and
     those without, then one row for each match that fails the release (its ID, severity,
     package, installed version and fixed versions);
   * exits non-zero when any match has severity `High` or `Critical` and fix state `fixed`;
   * exits non-zero, naming the problem, when the report is missing, is not JSON, or has no
     `matches` list, so a scan that did not run never reads as clean;
   * exits zero otherwise.

   The workflow appends the summary to the job's step summary, so it shows on the run's page
   whether the verdict passes or fails.
4. **What a failure stops.** `publish` needs `scan` as well as `check` and `build`. A failing
   scan of either leg means no `publish`: nothing is tagged under the version and nothing is
   attested. The legs' images stay in the registry by digest only, as after any failed run.
5. **Releasing.** `docs/releasing.md`'s "Read the run" step names the `scan` job and says where
   its summary is; its re-run paragraph says that a scan failure is fixed in a pull request,
   usually a rebuild that picks up the fix, and cut as the next pre-release.

## Threat model

What crosses the boundary: the scanner (the action and the Grype binary it downloads) and its
vulnerability database are other people's code and data, and they run in the release workflow.
The image's Debian packages are other people's code, which is the thing scanned.

* **Who controls what.** Anchore publishes the action, Grype and the database. GitHub runs
  the runner. The image's contents come from the Debian and Python base image publishers.
* **Already covered elsewhere.** Dependency and secret scanning run in the local suite
  (`pip-audit`, `npm audit`, gitleaks; locked-dependencies.md, ADR-0019), and release-images.md's
  Threat model covers the rest of the workflow. No scanning finding is filed.

What must be refused:

1. **A write token in the scanner's job.** The `scan` job's permissions are exactly
   `contents: read` (its checkout of `.github`) and `packages: read`: no `packages: write`,
   `id-token` or `attestations`. No secret other than its own `github.token` reaches it.
2. **An action that changes under its tag.** `anchore/scan-action` is pinned by a full
   40-character commit SHA, with the version in a comment, as every other `uses:` in the
   workflow is; Dependabot's `github-actions` entry moves it.
3. **A scan that did not run reading as clean.** A missing or unreadable report, or one with no
   `matches` list, fails the verdict (Behavior 3).
4. **A fixable High or Critical published.** The verdict fails, and `publish` does not run
   (Behaviors 3 and 4).
5. **Scanning something other than what is published.** The scan names the leg's digest, not
   a tag (Behavior 1).

## In scope

Acceptance criteria:

1. `scan-verdict` exits non-zero on a report with a `High` match whose fix state is `fixed`,
   and on one with a fixed `Critical`; and exits zero on a report whose `High` and `Critical`
   matches are all `not-fixed`, `wont-fix` or `unknown`, on one whose fixed matches are all
   `Medium` or lower, and on one with no matches
   (`tests/ci/test_scan_verdict.py`, with Grype-shaped reports).
2. It exits non-zero, naming the problem, on a missing file, a file that is not JSON, and a
   report with no `matches` key (the same tests).
3. Its summary counts the matches by severity, with and without a fix, and lists each failing
   match's ID, severity, package, installed version and fixed versions, and no passing match
   (the same tests).
4. `release.yml`: a `scan` job with permissions exactly `contents: read` and `packages: read`;
   it `needs` `build`; it runs once per leg; it downloads that leg's `digest-<index>` artifact; it scans
   `registry:ghcr.io/sjlxndr/sensable@sha256:<digest>`; its `anchore/scan-action` step has
   `fail-build: false` and `output-format: json`; its verdict step runs `.github/scan-verdict`
   on the action's `json` output and appends to `$GITHUB_STEP_SUMMARY`; `publish` `needs`
   `scan`. The existing properties still hold: SHA pins, no `${{` inside a `run:`, every
   checkout with `persist-credentials: false` and `ref: ${{ github.sha }}`
   (`tests/ci/test_release_workflow.py`; each new test is shown failing on a mutated copy).
5. Each refusal test above is shown failing with its check removed.
6. Docs: `docs/releasing.md` as Behavior 5 says; release-images.md's Deferred item points
   here and its refusal 2 names the `scan` job's permission; AGENTS.md's `.github/` and
   `tests/ci/` rows name `scan-verdict`; `CHANGELOG.md` has an entry under `Unreleased`.
7. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

## Out of scope

* Rescanning a published image on a schedule as new advisories appear.
* Failing on a High or Critical without a fix, or on a fixable Medium or lower.
* Ignore lists or VEX documents for accepted findings.
* Uploading the findings to GitHub code scanning (SARIF).
* Scanning the simulator's image or the other images `compose.yaml` pins.
* Scanning before the merge: the image the release ships exists only in the release run.

## Deferred

None.

## Assumptions

* Grype rather than Trivy: Trivy's GitHub Action had most of its version tags replaced with a
  credential stealer in March 2026 (GHSA-69fq-xp46-6x23). Pinning by commit guards against a
  moved tag either way; the choice avoids the action that was hit.
* `anchore/scan-action` v7.4.3 (an immutable release), which pins Grype v0.122.1. The local
  scan quoted above used Grype 0.124.0; the counts may differ slightly between versions.
* One `scan` job per leg on `ubuntu-latest`: Grype reads an arm64 image from the registry
  without running it, so no arm64 runner is needed.
* The verdict is a script, not the action's own `severity-cutoff` and `only-fixed`: the action
  filters what it reports by the same switch that decides failure, so it cannot fail on fixed
  matches only while reporting all of them.
* The verdict reads Grype's JSON (`matches[].vulnerability.severity`,
  `matches[].vulnerability.fix.state`, `fix.versions`, `matches[].artifact.name` and
  `version`), as Grype 0.124.0 writes it.
* The first real run is the next release's pre-release tag. A tag cut only to test the scan
  would publish an image under a pre-release of a version already released.
