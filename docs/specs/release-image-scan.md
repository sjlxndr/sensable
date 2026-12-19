# Spec: scan the release image before it is tagged

Status: implemented (PR #357)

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
  that has a fix (the owner's choice, 2026-12-19), and every finding is kept in the run's
  report.
* The scanner is third-party code, and the build jobs hold a token that can publish
  (`packages: write`). Scanning there would hand that token to it. The scan runs in a job of its
  own that holds only read permissions (`contents: read`, `packages: read`).
* ADR-0019 runs every check on the owner's computer, not in GitHub Actions, and ADR-0035 and
  release-images.md say the release workflow runs no test. The scan tests no code: it reads the
  image the release run built, which exists only in that run, so it cannot run before the merge.
  Those records gain a clause saying the workflow scans what it built.

## Problem

`release.yml` publishes `ghcr.io/sjlxndr/sensable:<version>` with nothing checking its OS
packages. The local suite audits the Python and npm locks before each merge (`pip-audit`,
`npm audit`), and the base images are pinned by digest, but nothing reads the Debian packages
the image ends up with. A Debian fix that the build did not pick up, or a vulnerable binary the
base image brings, would ship unnoticed.

## Behavior

1. **What is scanned.** After both build legs have pushed their image by digest, a `scan` job
   runs once per leg, on a matrix `leg: [0, 1]` that matches the build matrix's job indexes,
   so leg 0 is the amd64 build and leg 1 the arm64 one. Each:
   * sparse-checks out `.github` at the workflow's commit, for the verdict script;
   * downloads that leg's artifact by name (`digest-<leg>`, not a pattern), and turns the name
     of the one file in it into the image reference
     `registry:ghcr.io/sjlxndr/sensable@sha256:<digest>`, in a `run:` step that receives the
     paths through `env:` and writes a step output;
   * logs in to GHCR with its own `github.token` (`docker/login-action`), so a package GHCR
     created private can be read;
   * scans that reference, never a tag, so what is scanned is what `publish` joins.
2. **The scanner.** `anchore/scan-action`, pinned by commit, with `fail-build: false` and
   `output-format: json`: the report holds every match, fixed or not. With `fail-build: false`
   the action turns Grype reaching its `severity-cutoff` into a warning annotation rather than a
   failure, so most runs show that warning; the verdict, not the action, decides. Any other
   failure of the action (no report, a failed download) still fails the step. The Grype
   version is the one that commit of the action pins.
3. **The verdict.** `.github/scan-verdict REPORT`, a Python 3 script using only the standard
   library, reads the Grype JSON report and:
   * prints a Markdown summary: a count of matches by severity, split into those with a fix and
     those without, then one row for each match that fails the release (its ID, severity,
     package, installed version and fixed versions);
   * exits non-zero when any match has severity `High` or `Critical` and fix state `fixed`;
   * exits non-zero, naming the problem, when the report is missing, is not JSON, has no
     `matches` list, or holds a match without `vulnerability.id`, `vulnerability.severity`,
     `vulnerability.fix.state`, `vulnerability.fix.versions`, `artifact.name` or
     `artifact.version`, or whose `fix.versions` is not a list of strings, or with a severity
     outside Grype's set (`Negligible`, `Low`, `Medium`, `High`, `Critical`, `Unknown`) or a
     fix state outside its set (`fixed`, `not-fixed`, `wont-fix`, `unknown`), so a scan that
     did not run, or a Grype whose output changed, never reads as clean;
   * exits zero otherwise.

   The workflow appends the summary to the job's step summary, whether the verdict passes or
   fails; a refused report puts the problem there as well as in the log.
4. **Where the findings go.** Each leg uploads its full JSON report as an artifact,
   `scan-report-<leg>`, kept for the repository's default retention, whether the verdict passes
   or fails, whenever the scan step set its report's path (the action names the file
   `output`). The step summary is the overview; the artifact holds every match.
5. **What a failure stops.** `publish` needs `scan` as well as `check` and `build`. A failing
   scan of either leg means no `publish`: nothing is tagged under the version and nothing is
   attested. The legs' images stay in the registry by digest only, as after any failed run.
6. **Releasing.** `docs/releasing.md`'s "Read the run" step names the `scan` job, its summary
   and its report artifact. A fixable High or Critical means the build missed a fix: in a
   Debian package, which a rebuild picks up, or in a base image, which a pull request moving
   the base image's pin fixes. Either way the next tag is cut from `main` after that: on a
   pre-release, the next pre-release; on the release tag itself, which then published nothing,
   the next patch version through a new release pull request.

## Threat model

What crosses the boundary: the scanner (the action, the Grype install script and binary it
downloads) and its vulnerability database are other people's code and data, and they run in
the release workflow. The image's Debian packages are other people's code, which is the thing
scanned.

* **Who controls what.** Anchore publishes the action, Grype, its install script and the
  database. GitHub runs the runner. The image's contents come from the Debian and Python base
  image publishers.
* **Already covered elsewhere.** Dependency and secret scanning run in the local suite
  (`pip-audit`, `npm audit`, gitleaks; locked-dependencies.md, ADR-0019), and release-images.md's
  Threat model covers the rest of the workflow. No scanning finding is filed.

What must be refused:

1. **A write token in the scanner's job.** The `scan` job's permissions are exactly
   `contents: read` (its checkout of `.github`) and `packages: read`: no `packages: write`,
   `id-token` or `attestations`. No secret other than its own `github.token` reaches it.
2. **An action that changes under its tag.** `anchore/scan-action` and every other `uses:` in
   the job are pinned by a full 40-character commit SHA, with the version in a comment, as the
   rest of the workflow is; Dependabot's `github-actions` entry moves them.
3. **A scan that did not run, or whose output changed, reading as clean.** Every case
   Behavior 3 lists fails the verdict.
4. **A fixable High or Critical published.** The verdict fails, and `publish` does not run
   (Behaviors 3 and 5).
5. **Scanning something other than what is published.** The scan names the leg's digest, not
   a tag (Behavior 1).

## In scope

Acceptance criteria:

1. `scan-verdict` exits non-zero on a report with a `High` match whose fix state is `fixed`,
   and on one with a fixed `Critical`; and exits zero on a report whose `High` and `Critical`
   matches are all `not-fixed`, `wont-fix` or `unknown`, on one whose fixed matches are all
   `Medium` or lower or `Unknown`, and on one with `"matches": []`
   (`tests/ci/test_scan_verdict.py`, with Grype-shaped reports).
2. It exits non-zero, naming the problem in the log and the summary, on a missing file, a file
   that is not JSON, a report with no `matches` key, a match missing each field Behavior 3
   names, a `fix.versions` that is not a list, a severity outside the set (`high`, `Severe`)
   and a fix state outside it (`patched`) (the same tests).
3. Its summary counts the matches by severity, with and without a fix, and lists each failing
   match's ID, severity, package, installed version and fixed versions, and no passing match
   (the same tests).
4. `release.yml` (`tests/ci/test_release_workflow.py`; each new test is shown failing on a
   mutated copy):
   * a `scan` job with permissions exactly `contents: read` and `packages: read`, a
     `timeout-minutes`, and `needs: build`;
   * its matrix `leg` lists `0` and `1`, as many legs as the build matrix has;
   * its checkout is sparse, of `.github`;
   * it downloads the artifact `digest-${{ matrix.leg }}` by `name`;
   * a `docker/login-action` step for `ghcr.io` with `github.token`;
   * an `anchore/scan-action` step with `fail-build: false`, `output-format: json`, and an
     `image` that is a step output, built in a `run:` step from
     `registry:ghcr.io/sjlxndr/sensable@sha256:`;
   * a verdict step that runs `.github/scan-verdict` on the action's `json` output, through
     `env:`, and appends to `$GITHUB_STEP_SUMMARY`;
   * an `actions/upload-artifact` step for `scan-report-${{ matrix.leg }}` that runs whether
     the verdict passed or not, when the scan step set its report's path
     (`if: ${{ !cancelled() && steps.scan.outputs.json != '' }}`);
   * `publish` `needs` `check`, `build` and `scan`, and nothing lets it run past a failed scan:
     no `continue-on-error` on the `scan` job or its steps or on `publish`, no `if` on
     `publish`, and no `if` on the verdict step;
   * the scan step's inputs are exactly `image`, `fail-build` and `output-format`, so nothing
     filters the report, and the job names no `secrets`.

   The existing tests change where the new job meets them, and only there:
   `test_each_job_holds_only_what_it_needs` gains the `scan` job, and the test that `publish`
   waits for the builds expects `scan` too. The rest still hold unchanged: SHA pins, no `${{`
   inside a `run:`, every checkout with `persist-credentials: false` and
   `ref: ${{ github.sha }}`. A `MUTATIONS` entry replaces the first occurrence of its text, so
   an entry whose text the `scan` job repeats ahead of the job it was written for
   (`set -euo pipefail`) is made specific to that job.
5. Each refusal test above is shown failing with its check removed.
6. Docs:
   * `docs/releasing.md` as Behavior 6 says;
   * release-images.md: its Deferred item points here; its refusal 2 and In scope 3 name the
     `scan` job's permissions and that `publish` needs it; its first conflict bullet says the
     workflow also scans what it built;
   * ADR-0035 and ADR-0019's amendment paragraph say the same in a clause, and
     `release.yml`'s header comment too;
   * AGENTS.md: the Layout table's `.github/` row and the checks table's "`.github/` scripts"
     row name `scan-verdict`;
   * `CHANGELOG.md` has an entry under `Unreleased`.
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

* Grype rather than Trivy: Trivy's GitHub Action was compromised in March 2026
  (GHSA-69fq-xp46-6x23, affecting `aquasecurity/trivy-action` before 0.35.0). Pinning by
  commit guards against a moved tag either way; the choice avoids the action that was hit.
* `anchore/scan-action` v7.4.3 (an immutable release; commit `11983a5`), which pins Grype
  v0.122.1. The local scan quoted above used Grype 0.124.0; the counts may differ between
  versions.
* The action fetches Grype's install script by Grype's release tag and the vulnerability
  database at run time, neither pinned by content. Accepted: the job holds only read
  permissions, so a tampered scanner can at worst pass or fail a release wrongly, and cannot
  publish.
* One `scan` job per leg on `ubuntu-latest`: Grype reads an arm64 image from the registry
  without running it, and each leg pushes a single-platform image manifest
  (`provenance: false`), so no platform is chosen. The first pre-release run shows this
  holds.
* The verdict is a script, not the action's own switches: `only-fixed` drops unfixed matches
  from the report, and `severity-cutoff` decides failure on every match, fixed or not, so no
  combination fails on fixed matches only while reporting all of them.
* The verdict reads Grype's JSON as Grype 0.124.0 writes it: `matches` is a list, `[]` for a
  clean image (checked on `hello-world`), with the fields Behavior 3 names, and `fix.versions` a
  list on every match, fixed or not (checked on the 195 matches of the 0.2.0 report).
* The first real run is the next release's pre-release tag. A tag cut only to test the scan
  would publish an image under a pre-release of a version already released.
