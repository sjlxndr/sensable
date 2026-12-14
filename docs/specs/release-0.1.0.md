# Spec: cut v0.1.0

Status: implemented (PR #304)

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
   entry keeps one upgrade paragraph, for migration 0018 (#258), and points an install from
   before the rename to Sensable at the old changelog in git history, since only its steps say
   how to move `ZBUI_*` settings, `config/zbui.yaml` and the data files over.
2. **Tag now against "merge or close the Dependabot PRs before tagging"**
   (`docs/release-readiness.md`). Resolved: this change makes the branch; the tag and the GitHub
   release come after the open Dependabot PRs other than #6 are bundled and merged, on the
   owner's word. #6 (TypeScript 7) stays open, as the checklist line already says: its tools do
   not accept TypeScript 7 yet.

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
   `compose.yaml`, `compose.proxy.yaml` and `./sensable` read is a known key today, with the
   installed transports; no test keeps it so.
5. `app/pyproject.toml`, `simulator/pyproject.toml` and `web/package.json` all say `0.1.0`. There
   are no git tags.

## Design

### The image's revision label

- `./sensable` exports `SENSABLE_REVISION`, the checkout's full commit
  (`git rev-parse --verify HEAD 2>/dev/null || echo unknown`, the same form as
  `SENSABLE_BUILD_REF`'s line), unless the environment already sets it.
- `compose.yaml`'s `x-app` build args pass `REVISION: ${SENSABLE_REVISION:-unknown}`, so both
  colors get it through the anchor.
- In `app/Dockerfile`, `ARG REVISION` and the revision label move to the end of the runtime
  stage, after `CMD`. An `ARG` is in the environment of every `RUN` below it, so a value that
  changes with every commit, declared at the top, would rerun the apt upgrade and the pip
  install on every build; the Dockerfile already keeps `SENSABLE_BUILD_REF` below `npm ci` for
  the same reason. The other labels stay where they are.
- `REVISION` joins `CORE_KEYS`, the keys "Compose or ./sensable read".

### The changelog

`CHANGELOG.md` keeps its header and an empty `## [Unreleased]` for what comes next (CONTRIBUTING
and the PR template point there). Below it, `## [0.1.0] - <date>` says in a few short groups
what the release does: devices and transports, dashboard and charts, alerts and push, sign-in
and exposure, operations (setup, backup and restore, blue/green upgrades), and the security
baseline. One paragraph is for installs that ran `main` before the release, and carries every
step the old migration-0018 entry did:

- while still on the older version, stop the stack (`./sensable down`) and run `./sensable
  backup`, since an older version's backup copies the database files without pausing the
  database;
- write each bare IEEE address in `config/sensable.yaml` that names a device whose friendly name
  is something else as `zigbee:<address>`;
- upgrade with `./sensable build` then `./sensable up`; to go back, restore that backup with
  the older version, since the migration rewrites device IDs into a form older versions cannot
  read;
- the first start takes longer on a large install, and on TimescaleDB needs free disk for the
  decompressed chunks;
- blue/green does not cross it: every image that can run as a color already includes it.

A last line points an install from before the rename to Sensable at the old changelog at
commit `477217e`. Link references at the bottom point `[0.1.0]` at the GitHub release and
`[Unreleased]` at a compare from `v0.1.0`.

### The tag and the release (after the merge)

Not part of this PR. Once the Dependabot bundle has merged and the owner says so: tag `main`'s
head `v0.1.0`, and create the GitHub release from the `0.1.0` entry. Then close #257.

### release-readiness.md

#257 is ticked in this PR, as the file asks of the PR that closes an item; the issue itself
closes when the tag and release exist. #258's line, which points at "CHANGELOG's device-ID
entry", points at the `0.1.0` entry's upgrade paragraph instead.

## Acceptance criteria

1. `./sensable build` passes the checkout's full commit as `SENSABLE_REVISION` (test against a
   fake `docker` in a git checkout, `tests/ci/test_sensable.py`).
2. `docker compose config` gives both `app-blue` and `app-green` a `REVISION` build arg equal to
   `SENSABLE_REVISION`, and `unknown` when it is unset (`tests/ci/test_build_ref.py`).
3. Every `${SENSABLE_X` interpolation in the app image's build args (`app-blue`'s, from the
   `x-app` anchor) is in `CORE_KEYS`, and they include `SENSABLE_REVISION` (a test in
   `app/tests/test_setup.py`). The test is shown failing with `REVISION` missing from
   `CORE_KEYS`.
4. In a directory that is not a git checkout, `./sensable build` passes `SENSABLE_REVISION` as
   `unknown` (`tests/ci/test_sensable.py`).
5. `app/Dockerfile` declares `ARG REVISION` after the runtime stage's last `RUN` (a textual test
   in `tests/ci/test_build_ref.py`: the property is the order), and a scratch build with a
   different `SENSABLE_REVISION` reuses the cached apt and pip layers.
6. A built image's `org.opencontainers.image.revision` label is the commit it was built from:
   checked once with `docker inspect` on a scratch build.
7. `CHANGELOG.md` has an empty `## [Unreleased]`, then `## [0.1.0] - <date>`, and no other
   version sections; `grep -ci zbui CHANGELOG.md` prints 1, the line pointing an install from
   when Sensable was called zbui at the old changelog; its upgrade paragraph carries each step
   the Design lists.
8. `docs/release-readiness.md` ticks #257, and #258's line points at the `0.1.0` entry.
9. The spec's Status line reads `implemented (PR #304)` in the last commit before attestation.
10. `.github/local-suite` passes on the head (through `merge-queue --attest-only`).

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
- `REVISION` in `CORE_KEYS` lets `.env` set a key that has no effect, since `./sensable` always
  exports `SENSABLE_REVISION` and Compose prefers the shell's value; `SENSABLE_BUILD_REF` is the
  same. The key is there because Compose reads it.
- Criterion 3 checks the app image's build args, not every name Compose reads: the rest include
  `SENSABLE_ZIGBEE2MQTT_*`, which only the installed transport makes known, and a core test must
  pass with every transport folder deleted (`.github/kind-removal`).
- The link references to the release and the compare are dead between the merge and the tag.
- The README gets no migration-0018 note (#258 named it too): the README is for a fresh
  install, which never crosses 0018; the changelog carries it.
- No Threat model: the change handles the repository's own commit hash and text, nothing from
  outside it.
