# Spec: prebuilt images on release tags

Status: implemented (PR #353)

Settles [#279](https://github.com/sjlxndr/sensable/issues/279), the follow-up to #255, whose
v0.1.0 answer was a README note that the first `./sensable up` builds the image. The decision
record is [ADR-0035](../adr/0035-release-images-built-by-a-tag-workflow.md).

Superseded in part by [version-from-checkout.md](version-from-checkout.md): `.env` no longer
names the version. A published image's version is the release tag at the checkout's `HEAD`,
which also reverses the Out of scope line on deriving it from the checkout's tag; behavior 5 and
criteria 4, 6 and 7 read with that, and the Assumptions bullet on `SENSABLE_VERSION_BLUE` and
`SENSABLE_VERSION_GREEN` is void.

**Audience:** whoever implements or reviews #279, whoever cuts a release, and an operator who
would rather pull a release's image than build one. It says what a tag publishes, what stops a
tag from publishing, and how an install opts in.

**Where the constraints conflict:**

* ADR-0019 runs every check on the owner's computer and no check in GitHub Actions, yet an
  arm64 image built natively needs an arm64 machine, which the owner's is not. The workflow
  builds and publishes only; it runs no test, and refuses a commit the local suite did not
  attest, so the checks still happen in one place. (Amended: it also scans the image it built
  before tagging it, [release-image-scan.md](release-image-scan.md).)
* The workflow runs only when a tag is pushed, so the only full test of it is a tag. A
  pre-release tag (`v0.2.0-rc.1`) is the first run, and the tests here cover what can run
  without GitHub: the script it calls, and properties of the workflow file.
* The owner's own deployment builds `main` with each change, and the published image exists
  only for tags; opting in is per install, so the default stays the local build (the owner's
  choice, 2026-12-18).

## Problem

`./sensable` builds the app image from the checkout: `cmd_setup` when the image is missing,
`cmd_standup` on every standup (`dc build`). A first start downloads the base images, builds the
web app and installs the Python and OS packages, which takes long on a small host such as a
Raspberry Pi. Nothing publishes an image; v0.1.0 has none, so the first image is the next
release's.

## Behavior

1. **A tag publishes.** Pushing a tag `vMAJOR.MINOR.PATCH`, or one with a pre-release suffix
   (`v0.2.0-rc.1`), runs `.github/workflows/release.yml`. It builds `app/Dockerfile` for
   `linux/amd64` on a GitHub-hosted amd64 runner and for `linux/arm64` on a GitHub-hosted arm64
   runner, joins the two into one multi-arch image, and pushes it to
   `ghcr.io/sjlxndr/sensable:<version>`, where `<version>` is the tag without its `v`. No other
   tag (`latest`, `0.2`) is pushed. Every checkout takes the workflow's commit (`github.sha`,
   the one the tag named when it was pushed), never the tag by name, so the commit
   `release-check` passed is the commit that is built.
2. **What the image says.** The build args are `VERSION=<version>`,
   `SENSABLE_BUILD_REF=<tag>`, `REVISION=<the commit>` and
   `SOURCE=https://github.com/sjlxndr/sensable`. The first three are what a local build of that
   tag passes (`compose.yaml`'s `x-app` build args), so the version, revision labels and the UI's
   version stamp read the same; a local build leaves `SOURCE` at `app/Dockerfile`'s default, so
   only the published image's `org.opencontainers.image.source` label names the repository,
   which is what links the GHCR package to it.
3. **Provenance.** The workflow attests the image's build provenance with
   `actions/attest-build-provenance`, naming the joined image's digest, with
   `push-to-registry: true`, so
   `gh attestation verify oci://ghcr.io/sjlxndr/sensable:<version> --repo sjlxndr/sensable`
   checks that this repository's workflow built it.
4. **What stops a tag.** Before anything builds, `.github/release-check TAG COMMIT REPO LOGIN`
   runs in a checkout of the commit holding at least `.github/` and `app/pyproject.toml`, and
   passes only when:
   * the tag is `v` then a SemVer 2.0.0 version without build metadata: `MAJOR.MINOR.PATCH`,
     each a number without leading zeros, then optionally `-` and dot-separated pre-release
     identifiers, each non-empty, of letters, digits and hyphens, and a numeric one without
     leading zeros (`rc.1`, not `rc.01`). A `+` anywhere is refused, since a Docker tag cannot
     carry it;
   * its `MAJOR.MINOR.PATCH` equals `version` in `app/pyproject.toml`, so a tag on a commit that
     was not cut as that release publishes nothing;
   * the commit is on `main` (GitHub's compare of `main` with it says `identical` or `behind`);
   * and `.github/check-attested REPO COMMIT LOGIN` passes, with `LOGIN` from the `ATTESTED_BY`
     repository variable: the commit is a pull request's merge whose head the local suite
     attested.

   It prints `version=<version>` for the workflow to use as the image's tag and `VERSION`. Any
   other case exits non-zero with the reason, and the build jobs, which need it, do not run.
5. **Opting in.** An install sets, in `.env`, `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and
   `SENSABLE_VERSION=<version>`, in a checkout of that version's tag. When `SENSABLE_IMAGE`
   names a registry, `./sensable` pulls where it would build:
   * `cmd_setup` runs `docker pull` on the image when it is missing, rather than `dc build`;
   * `cmd_standup` runs `dc pull app-<color>` rather than `dc build app-<color>`.

   `SENSABLE_IMAGE` names a registry when it contains a `/` and the part before the first `/`
   contains a `.` or a `:`, or is `localhost`: the rule Docker uses to tell a registry host from
   a Docker Hub namespace. Any other value, the default `sensable` among them, builds as today.
   With a registry image and no `SENSABLE_VERSION`, both verbs stop before pulling, with a
   message naming `SENSABLE_VERSION`, rather than pulling the tag `local`. A failed pull stops
   the verb with Docker's message, as a failed build does. `./sensable build` still builds,
   whatever the image is named; on an opted-in install that replaces the pulled image under the
   same tag, which the README says.
6. **Releasing.** `docs/releasing.md` says how a release is cut, in order: a pull request that
   sets `version` in `app/pyproject.toml` and moves the changelog's `Unreleased` section under
   the version, merged through `merge-queue` (a merge commit, so `check-attested` can read it);
   a tag `v<version>` on that merge commit, pushed; the workflow's run read; the image pulled
   anonymously (and the package made public once, if GHCR created it private);
   `gh attestation verify` run on it; and the GitHub release written from the changelog
   section. A pre-release tag goes through the same steps before the release's own.
7. **Licenses in the image.** `NOTICE` says the image carries Python packages and Debian
   packages under their own licenses, kept in the image (each third-party Python package's
   `dist-info` directory, each Debian package's `/usr/share/doc/<package>/copyright`). It names
   the three runtime Python packages under MPL-2.0 (`certifi`, `py-vapid`, `pywebpush`): they are
   installed as their published wheels, which contain their source, and the same versions are on
   PyPI, as `app/requirements.txt` pins them. It says `paho-mqtt`, offered as `EPL-2.0 OR
   BSD-3-Clause`, is used under BSD-3-Clause, and that the Debian packages are Debian's own
   binaries, unmodified, whose source is in Debian's archive.

## Threat model

What crosses the boundary: code other people control runs in the workflow, which holds a token
that can publish (`packages: write`); and the image goes out to other people's machines.

* **Who controls what.** The GitHub Actions (docker's, GitHub's) and the base images belong to
  their publishers; the Python and npm packages to theirs. Tags and `main` are pushed only by
  someone with write access to this repository, and the workflow's only trigger is the push of
  a tag.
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
   `attestations: write`, and the scan job `contents: read` and `packages: read`
   ([release-image-scan.md](release-image-scan.md)). Every `actions/checkout` sets
   `persist-credentials: false`.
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
2. It refuses, each with a message naming the reason: a tag without the `v`; with a fourth
   number; with a leading zero in `MAJOR`, `MINOR` or `PATCH`; with an empty pre-release, an
   empty identifier (`rc..1`), a character outside the set, or a numeric identifier with a
   leading zero (`rc.01`); with build metadata (`+build`); a version other than
   `app/pyproject.toml`'s; a compare that says `ahead` or `diverged`, or fails; and a commit
   `check-attested` refuses. Each refusal test is shown failing with its check removed.
3. `release.yml`, loaded with PyYAML (which reads the `on:` key as `True`): triggered by `push` with
   `tags` only; top-level `permissions: {}`; each job's permissions exactly those the Threat model's
   refusal 2 lists; every checkout with `persist-credentials: false` and `ref: ${{ github.sha }}`;
   no `${{` inside a `run:`; the build jobs `needs` the check job, the scan jobs the build jobs, and
   the join job the check, build and scan jobs; the amd64 leg on `ubuntu-24.04` and the arm64 leg on
   `ubuntu-24.04-arm`; the build step's `build-args` set `VERSION`, `SENSABLE_BUILD_REF`, `REVISION`
   and `SOURCE` as Behavior 2 says, from the check job's `version` output; the only tag created is
   `ghcr.io/sjlxndr/sensable:<version>`; an `actions/attest-build-provenance` step with
   `push-to-registry: true`. Every `uses:` is pinned by a 40-character SHA, checked on the file's
   text, since the property is the text (`tests/ci/test_release_workflow.py`; each test is shown
   failing on a mutated copy).
4. With `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and `SENSABLE_VERSION=0.2.0` in `.env`,
   `standup green` runs `compose pull app-green` and no `build`, and `setup` with the image
   missing runs `docker pull ghcr.io/sjlxndr/sensable:0.2.0` and no `build`
   (`tests/ci/test_sensable.py`, fake `docker`).
5. The registry rule, through both verbs: `ghcr.io/x`, `docker.io/x`, `registry:5000/x`,
   `localhost/x` and `localhost:5000/x` pull; the default, `sensable`, `myorg/sensable` and
   `my.app` (no `/`) build (the same tests).
   `./sensable build` runs `compose build` with a registry image too.
6. A failed pull stops `standup` before `compose up`, and `setup` before `docker run`; a
   registry image without `SENSABLE_VERSION` stops both before any pull, naming
   `SENSABLE_VERSION` (the same tests).
7. The docs: `README.md`'s Requirements and Quick start no longer say every install builds the
   image and say how to opt in, from which release, and what an opted-in install runs to
   upgrade (a new `SENSABLE_VERSION`, the new tag checked out, `standup` and `cutover`) in place
   of `build`; the README says `./sensable build` on an opted-in install replaces the pulled image;
   `.env.example` carries the two settings, commented out; `docs/releasing.md`
   carries Behavior 6's steps; `NOTICE` carries Behavior 7's paragraphs; `CHANGELOG.md` has an
   `Added` entry; AGENTS.md's `.github/` row names `release-check` and `release.yml`, and its
   `.github/workflows/` row says how `release.yml` is tested; ADR-0019 points at ADR-0035.
8. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

## Out of scope

* Building or pushing an image for any commit that is not a release tag, and the simulator's
  image (a development tool, built locally under the `dev` profile).
* Making the published image the default, or deriving it from the checkout's tag (the owner's
  choice, 2026-12-18).
* Signing beyond the provenance attestation (cosign keys, Notary), and pinning an install by
  digest.
* A `SOURCE` build arg for local builds.
* Cutting the next release itself: the version bump, the tag and the first run, which follow
  the merge on the owner's word, by `docs/releasing.md`.
* CI for pull requests from forks (#277).

## Deferred

* Scanning the published image's OS packages for known vulnerabilities in the workflow (the
  locks are audited before the merge; Debian's are upgraded at build time but not audited):
  [#354](https://github.com/sjlxndr/sensable/issues/354), specified in
  [release-image-scan.md](release-image-scan.md).

## Assumptions

* The repository is public: GitHub's hosted arm64 runners are free, and artifact attestations
  available, for public repositories. Made private, the workflow would need a paid plan.
* The amd64 and arm64 legs build on GitHub's native runners and are joined by digest, the
  pattern docker's documentation gives for distributing a build across runners, rather than one
  job emulating arm64 under QEMU.
* Only the exact version is tagged: an install names the version it runs, and a moving tag such
  as `latest` would let a pull skip a migration's cutover backup.
* Re-pushing a tag republishes that version, so a version names what was published last under
  it, not a digest. Only someone with write access can, and the workflow does not guard
  against it.
* With `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` set on an opted-in install,
  `standup` pulls only that color's image; the renderer's (`SENSABLE_VERSION`) is pulled by
  `setup`, as today it is built by it.
* GHCR may create the package private on its first push; if the pre-release's anonymous pull
  fails, the owner makes the package public once in its settings (`docs/releasing.md` says so).
* `NOTICE`'s account of the MPL-2.0, EPL-2.0 and Debian packages is the project's reading of
  their terms, not legal advice.
* The workflow's first full test is the pre-release tag after this merges; the local tests
  cannot run GitHub's runners.
