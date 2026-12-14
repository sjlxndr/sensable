# Spec: cut v0.1.0

Status: proposed

Issue: [#257](https://github.com/sjlxndr/sensable/issues/257) (changelog, version stamp and tag),
with [#258](https://github.com/sjlxndr/sensable/issues/258)'s migration-0018 note.

## Audience

- **Someone installing Sensable for the first time from the `v0.1.0` tag or its GitHub
  release.** They read the release notes to learn what they are getting and whether anything
  needs care; nothing earlier applies to them.
- **The owner, whose own install predates the release** and has already applied every change
  the old changelog describes.
- **Anyone reporting a bug**, who gives the version from the UI's corner stamp, and a
  maintainer who reads the image's labels (`docker inspect`) to find the commit it was built
  from.

## Conflicts

1. **"A short changelog" against "keep upgrade notes".** The 650-line *Unreleased* section is
   per-change upgrade notes for installs that ran `main` before a release existed. Resolved by
   the owner (2026-12-14): a short `0.1.0` entry; the detail is left to git and the specs. The
   one note that can still bite, upgrading across migration 0018, goes into the entry.
2. **Tag now against "merge or close the Dependabot PRs before tagging"**
   (`docs/release-readiness.md`). Resolved: this change makes the branch; the tag and the GitHub
   release come after the Dependabot bundle has merged, on the owner's word.

## Current behavior

1. `CHANGELOG.md` holds everything under `## [Unreleased]` (Added, Changed, Fixed, Security):
   650 lines, which still name `ZBUI_*` variables, `config/zbui.yaml` and `./zbui`.
2. `app/Dockerfile` labels the image `org.opencontainers.image.revision="${REVISION}"` from
   `ARG REVISION=unknown`, but `compose.yaml`'s `x-app` build args pass only `VERSION` and
   `SENSABLE_BUILD_REF`, so every image is labeled `revision=unknown`.
3. `./sensable` exports `SENSABLE_BUILD_REF` (`git describe --tags --always --dirty`), which the
   UI stamps in its corner (PR #235). Nothing computes the commit.
4. `setup` refuses a `SENSABLE_*` key in `.env` that is not in `CORE_KEYS`, `PASS_THROUGH` or a
   transport's keys (`known_keys` in `app/src/sensable/setup.py`). Every `SENSABLE_*` variable
   `compose.yaml`, `compose.proxy.yaml` and `./sensable` read is a known key today; no test
   keeps it so.
5. `app/pyproject.toml`, `simulator/pyproject.toml` and `web/package.json` all say `0.1.0`. There
   are no git tags.

## Design

### The image's revision label

- `./sensable` exports `SENSABLE_REVISION`, the checkout's full commit
  (`git rev-parse HEAD`), else `unknown`, unless the environment already sets it, as it does for
  `SENSABLE_BUILD_REF`.
- `compose.yaml`'s `x-app` build args pass `REVISION: ${SENSABLE_REVISION:-unknown}`, so both
  colors get it through the anchor, and the Dockerfile's existing label uses it.
- `REVISION` joins `CORE_KEYS`, the keys "Compose or ./sensable read".

### The changelog

`CHANGELOG.md` keeps its header and an empty `## [Unreleased]` for what comes next (CONTRIBUTING
and the PR template point there). Below it, `## [0.1.0] - <date>` says in a few short groups
what the release does: devices and transports, dashboard and charts, alerts and push, sign-in
and exposure, operations (setup, backup and restore, blue/green upgrades), and the security
baseline. One paragraph is for installs that ran `main` before the release: upgrade across
migration 0018 with `./sensable build` then `./sensable up` after a backup, never `cutover`
back across it. A link reference at the bottom points `[0.1.0]` at the GitHub release.

### The tag and the release (after the merge)

Not part of this PR. Once the Dependabot bundle has merged and the owner says so: tag `main`'s
head `v0.1.0`, and create the GitHub release from the `0.1.0` entry. Then close #257.

### release-readiness.md

#257 is ticked in this PR, as the file asks of the PR that closes an item; the issue itself
closes when the tag and release exist.

## Acceptance criteria

1. `./sensable build` passes the checkout's full commit as `SENSABLE_REVISION` (test against a
   fake `docker` in a git checkout, `tests/ci/test_sensable.py`).
2. `docker compose config` gives both `app-blue` and `app-green` a `REVISION` build arg equal to
   `SENSABLE_REVISION`, and `unknown` when it is unset (`tests/ci/test_build_ref.py`).
3. Every `SENSABLE_*` variable that `compose.yaml`, `compose.proxy.yaml` or `./sensable` reads
   is a known `.env` key for setup (a test in `app/tests/test_setup.py`); it fails without
   `REVISION` in `CORE_KEYS`.
4. `CHANGELOG.md` has an empty `## [Unreleased]`, then `## [0.1.0] - <date>`, and no other
   version sections; it names no `zbui`/`ZBUI` term; it says upgrading across migration 0018 is
   forward-only and how to do it.
5. A built image's `org.opencontainers.image.revision` label is the commit it was built from:
   checked once with `docker inspect` on a scratch build.
6. `docs/release-readiness.md` ticks #257.
7. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

## Out of scope

- The tag and the GitHub release themselves (after the merge, on the owner's word).
- The image's `org.opencontainers.image.version` label, which comes from `SENSABLE_VERSION`
  (default `0.0.0`), the same variable that names the image's tag for blue/green; changing it
  is its own change.
- Making `cutover` refuse a target across a non-reversible migration (#258's optional fix).
- Publishing prebuilt images on release tags (#279).
- Moving the old changelog's detail into a doc.

## Deferred

None.

## Assumptions

- The `0.1.0` heading's date is the day this PR merges; if the tag comes later, the date is
  corrected in the tagging step only if it would mislead.
- `SENSABLE_REVISION` is the full 40-character commit, which is what the OCI annotation spec
  asks for; `-dirty` stays the build ref's business.
- No Threat model: the change handles the repository's own commit hash and text, nothing from
  outside it.
