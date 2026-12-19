# Spec: prebuilt images on release tags

Status: draft

Settles [#279](https://github.com/sjlxndr/sensable/issues/279), the follow-up to #255, whose
v0.1.0 answer was a README note that the first `./sensable up` builds the image. The decision
record is [ADR-0035](../adr/0035-release-images-built-by-a-tag-workflow.md).

**Audience:** whoever implements or reviews #279, whoever cuts a release, and an operator who
would rather pull a release's image than build one. It says what a tag publishes, what stops a
tag from publishing, and how an install opts in.

**Where the constraints conflict:**

* ADR-0019 runs every check on the owner's computer and no check in GitHub Actions, yet an
  arm64 image built natively needs an arm64 machine, which the owner's is not. The workflow
  builds and publishes only; it runs no test, and refuses a commit the local suite did not
  attest, so the checks still happen in one place.
* The workflow runs only when a tag is pushed, so the only full test of it is a tag. A
  pre-release tag (`v0.2.0-rc.1`) is the first run, and the tests here cover what can run
  without GitHub: the scripts it calls, and properties of its text.
* The owner's own deployment builds `main` with each change, and the published image exists
  only for tags; opting in is per install, so the default stays the local build (the owner's
  choice, 2026-12-18).

## Problem

`./sensable` builds the app image from the checkout: `cmd_setup` when the image is missing,
`cmd_standup` on every standup (`dc build`). A first start downloads the base images, builds the
web app and installs the Python and OS packages, which takes long on a small host such as a
Raspberry Pi. Nothing publishes an image.

## Behavior

1. **A tag publishes.** Pushing a tag `vMAJOR.MINOR.PATCH`, or one with a pre-release suffix
   (`v0.2.0-rc.1`), runs `.github/workflows/release.yml`. It builds `app/Dockerfile` for
   `linux/amd64` on a GitHub-hosted amd64 runner and for `linux/arm64` on a GitHub-hosted arm64
   runner, joins the two into one multi-arch image, and pushes it to
   `ghcr.io/sjlxndr/sensable:<version>`, where `<version>` is the tag without its `v`. No other
   tag (`latest`, `0.2`) is pushed.
2. **What the image says.** The build args are `VERSION=<version>`,
   `SENSABLE_BUILD_REF=<tag>`, `REVISION=<the tag's commit>` and
   `SOURCE=https://github.com/sjlxndr/sensable`, so the labels and the UI's version stamp read
   as a local build of that tag would.
3. **Provenance.** The workflow attests the image's build provenance with
   `actions/attest-build-provenance` and pushes the attestation to the registry, so
   `gh attestation verify oci://ghcr.io/sjlxndr/sensable:<version> --repo sjlxndr/sensable`
   checks that this repository's workflow built it.
4. **What stops a tag.** Before anything builds, `.github/release-check TAG COMMIT REPO LOGIN`
   passes only when:
   * the tag is `v` then a SemVer version, `MAJOR.MINOR.PATCH` with an optional
     `-` and dot-separated pre-release identifiers of letters, digits and hyphens;
   * its `MAJOR.MINOR.PATCH` equals `version` in `app/pyproject.toml` at that commit, so a tag
     on a commit that was not cut as that release publishes nothing;
   * the commit is on `main` (GitHub's compare of `main` with it says `identical` or `behind`);
   * and `.github/check-attested REPO COMMIT LOGIN` passes, with `LOGIN` from the `ATTESTED_BY`
     repository variable: the commit is a pull request's merge whose head the local suite
     attested.

   It prints `version=<version>` for the workflow to use. Any other case exits non-zero with
   the reason, and the build jobs, which need it, do not run.
5. **Opting in.** An install sets, in `.env`, `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and
   `SENSABLE_VERSION=<version>`, in a checkout of that version's tag. When `SENSABLE_IMAGE`
   names a registry, `./sensable` pulls where it would build:
   * `cmd_setup` runs `docker pull` on the image when it is missing, rather than `dc build`;
   * `cmd_standup` runs `dc pull app-<color>` rather than `dc build app-<color>`.

   `SENSABLE_IMAGE` names a registry when the part before its first `/` contains a `.` or a
   `:`, or is `localhost`: the rule Docker uses to tell a registry host from a Docker Hub
   namespace. Any other value, the default `sensable` among them, builds as today. A failed pull
   stops the verb with Docker's message, as a failed build does. `./sensable build` still
   builds, whatever the image is named.
6. **Releasing.** `docs/releasing.md` says how a release is cut: a pull request that sets
   `version` in `app/pyproject.toml` and moves the changelog's `Unreleased` section under the
   version, merged through `merge-queue`; then a tag on that merge commit, pushed; then the
   workflow's run checked, the image's anonymous pull and its attestation checked, and the
   GitHub release written from the changelog section.
7. **Licenses in the image.** `NOTICE` says the image carries Python packages and Debian
   packages under their own licenses, kept in the image (each third-party Python package's
   `dist-info` directory, each Debian package's `/usr/share/doc/<package>/copyright`), and names the three
   runtime packages under MPL-2.0 (`certifi`, `py-vapid`, `pywebpush`): they are installed as
   their published wheels, which contain their source, and the same versions are on PyPI, as
   `app/requirements.txt` pins them.

## Threat model

What crosses the boundary: code other people control runs in the workflow, which holds a token
that can publish (`packages: write`); and the image goes out to other people's machines.

* **Who controls what.** The GitHub Actions (docker's, GitHub's) and the base images belong to
  their publishers; the Python and npm packages to theirs. Tags and `main` are pushed only by
  someone with write access to this repository, and the workflow's triggers are only the push
  of a tag.
* **Already covered elsewhere.** The packages are locked with hashes and audited
  (`pip-audit`, `npm audit`) by the local suite before a merge; the base images are pinned by
  digest; gitleaks runs in the local suite (locked-dependencies.md, ADR-0019). The repository's
  dependency and secret scanning therefore already run, so no scanning finding is filed.

What must be refused:

1. **An event someone else controls.** The workflow runs on `push` of tags only: no
   `pull_request`, `pull_request_target`, `issue_comment`, `workflow_run` or other trigger
   that a fork or a commenter can fire.
2. **More token than a job needs.** The workflow's top-level `permissions` is empty; the check
   job holds `contents: read` and `statuses: read`, the build jobs `contents: read` and
   `packages: write`, the job that joins and attests `packages: write`, `id-token: write` and
   `attestations: write`. Every `actions/checkout` sets `persist-credentials: false`.
3. **An action that changes under its tag.** Every `uses:` names a full 40-character commit
   SHA, with the version in a comment, as `attested.yml` does; Dependabot's `github-actions`
   entry moves them.
4. **A value spliced into a script.** No `run:` contains a `${{ ... }}` expression; values reach
   scripts through `env:`, so a tag name cannot become shell code.
5. **A commit nobody tested, or a tag that is not a release.** `release-check` refuses each
   case Behavior 4 lists, and the build does not start.

## In scope

Acceptance criteria:

1. `release-check` prints `version=0.2.0` for `v0.2.0` and `version=0.2.0-rc.1` for
   `v0.2.0-rc.1`, with `app/pyproject.toml` at `0.2.0`, an `identical` or `behind` compare and a
   passing `check-attested` (tests against a fake `gh`, in `tests/ci/test_release_check.py`).
2. It refuses, each with a message naming the reason: a tag without the `v`, with a fourth
   number, with leading zeros, or with an empty or invalid pre-release; a version other than
   `app/pyproject.toml`'s; a compare that says `ahead` or `diverged`; and a commit
   `check-attested` refuses. Each refusal test is shown failing with its check removed.
3. `release.yml`'s text: triggered by `push` with `tags` only; top-level `permissions: {}`; each
   job's permissions exactly those refusal 2 lists; every `uses:` pinned by a 40-character SHA;
   every checkout with `persist-credentials: false`; no `${{` inside a `run:`; the build jobs
   `needs` the check job; the amd64 leg on `ubuntu-24.04` and the arm64 leg on
   `ubuntu-24.04-arm` (tests in `tests/ci/test_release_workflow.py`, which assert on text
   because the property is the text; each is shown failing on a mutated copy).
4. With `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` in `.env`, `standup green` runs
   `compose pull app-green` and no `build`, and `setup` with the image missing runs
   `docker pull ghcr.io/sjlxndr/sensable:<version>` and no `build`
   (`tests/ci/test_sensable.py`, fake `docker`).
5. With the default image, `myorg/sensable` or `sensable` set, both build as before; with
   `localhost:5000/sensable` or `localhost/sensable`, both pull (the same tests).
6. A failed pull stops `standup` before `compose up` (the same tests).
7. `README.md`'s quick start no longer says no image is published, and says how to opt in;
   `.env.example` carries the two settings, commented out; `docs/releasing.md` exists;
   `NOTICE` carries Behavior 7's paragraph; `CHANGELOG.md` has an `Added` entry; AGENTS.md's
   `.github/` row names `release-check` and `release.yml`.
8. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

## Out of scope

* Building or pushing an image for any commit that is not a release tag, and the simulator's
  image (a development tool, built locally under the `dev` profile).
* Making the published image the default, or deriving it from the checkout's tag (the owner's
  choice, 2026-12-18).
* Signing beyond the provenance attestation (cosign keys, Notary).
* Cutting the next release itself: the version bump, the tag and the first run, which follow
  the merge on the owner's word, by `docs/releasing.md`.
* CI for pull requests from forks (#277).

## Deferred

* Scanning the published image's OS packages for known vulnerabilities in the workflow (the
  locks are audited before the merge; Debian's are upgraded at build time but not audited).

## Assumptions

* The amd64 and arm64 legs build on GitHub's native runners and are joined by digest, the
  pattern docker's documentation gives for distributing a build across runners, rather than one
  job emulating arm64 under QEMU.
* Only the exact version is tagged: an install pins what it runs, and a moving tag such as
  `latest` would let a pull skip a migration's cutover backup.
* Re-pushing a tag republishes that version. Only someone with write access can, and the
  workflow does not guard against it.
* GHCR may create the package private on its first push; if the pre-release's anonymous pull
  fails, the owner makes the package public once in its settings (`docs/releasing.md` says so).
* `NOTICE`'s account of the MPL-2.0 packages is the project's reading of MPL-2.0's
  source-availability terms, not legal advice.
* The workflow's first full test is the pre-release tag after this merges; the local tests
  cannot run GitHub's runners.
