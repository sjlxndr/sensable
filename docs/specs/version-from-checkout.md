<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the published image's version comes from the checkout's release tag

Status: draft

Amends [release-images.md](release-images.md) (behaviors 4 to 6, criterion 6, and the Out of
scope line on deriving the version from the checkout's tag),
[ADR-0035](../adr/0035-release-images-built-by-a-tag-workflow.md) (opting in is one setting, not
two), [standup-keeps-previous-image.md](standup-keeps-previous-image.md) (criterion 2),
[blue-green-standup.md](blue-green-standup.md) and
[renderer-follows-setup.md](renderer-follows-setup.md) (the per-color version variables), and
[transports.md](transports.md) (the "**The CLI** takes `SENSABLE_IMAGE` and `SENSABLE_VERSION`"
bullet and criterion 35): `.env` no longer names the app image's version.

## Audience

The operator installing or upgrading from a published image, and whoever next changes how
`./sensable` or `compose.yaml` names the app image. They use it to know where the version comes
from, what a checkout must be at to run a published image, and what to do with an `.env` that
still sets the version.

Constraints that pull against each other:

* The version must not be settable, yet the e2e runners and the local suite name their own builds
  (`e2e`, `suite-<sha>`) through `SENSABLE_VERSION` so that a run never overwrites the operator's
  image. Resolved: those are tags for locally built images, which keep reading the shell variable;
  only a published image's version is fixed by the checkout.
* Blue/green lets the old color keep running the old release, which looks like it needs a version
  per color. It does not: `standup` starts only the idle color (`up -d --no-deps`), `cutover` and
  its abort only start, stop and exec, and `up` enables only the active color's profile, so the old
  color's container keeps its image by ID until `retire` or `restore` removes it.
* Going back to a release from before this change runs that release's `./sensable`, which still
  needs `SENSABLE_VERSION`, while this change tells the operator to delete it from `.env`.
  Resolved: that older CLI reads the shell first, so the way back names it there for that one run.

## Requirement

An install that runs the published image sets `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and
`SENSABLE_VERSION=<version>` in `.env`, and must also check out that version's tag, because
`compose.yaml` and `./sensable` come from the checkout. The version is written twice, once by hand,
and nothing stops the two from disagreeing: one release's compose file and CLI then run against
another release's image.

The release tag is what defines a release: `.github/release-check` takes the image's version from
the tag (`version="${tag#v}"`, pre-release suffix included), and only checks that the tag's
`MAJOR.MINOR.PATCH` equals `app/pyproject.toml`'s `version`. The owner asked, 2026-12-24, that the
version come from the distribution rather than from configuration, and chose the checkout's tag
over `app/pyproject.toml`, which cannot name a pre-release. This reverses, for the version only,
release-images.md's Out of scope line "deriving it from the checkout's tag (the owner's choice,
2026-12-18)"; opting in to the published image stays a per-install choice, by `SENSABLE_IMAGE`.

## Behavior

1. **The checkout's release tag.** When `SENSABLE_IMAGE` names a registry (`registry_image` in
   `./sensable`, unchanged), every verb but `help` and `ca` takes the app image's version from the
   release tag at the checkout's `HEAD`: a tag of the form `.github/release-check` accepts (`v`,
   then `MAJOR.MINOR.PATCH`, optionally `-PRE-RELEASE`), without its `v`. It exports that as
   `SENSABLE_VERSION` before it runs Compose, so `compose.yaml` interpolates the same tag. A
   checkout of `v0.5.0` pulls and runs `ghcr.io/sjlxndr/sensable:0.5.0`; a checkout of
   `v0.5.0-rc.1`, `ghcr.io/sjlxndr/sensable:0.5.0-rc.1`.
2. **More than one release tag at `HEAD`.** A pre-release and its release are cut on the same
   commit (docs/releasing.md), so `HEAD` can carry both. The release tag (no pre-release suffix)
   wins. With no release tag and more than one pre-release tag, the verb stops with a message
   naming them.
3. **Not at a release tag.** With a registry image and no release tag at `HEAD` (a branch such as
   `main`, a commit between releases, or a directory that is not a git checkout), the verb stops
   with a message saying to check out the release's tag.
4. **Not settable for a published image.** With a registry image, a `SENSABLE_VERSION` set in the
   shell stops the verb, with a message saying the version comes from the checkout's tag.
5. **Not in `.env` at all.** An `.env` that sets `SENSABLE_VERSION`, `SENSABLE_VERSION_BLUE` or
   `SENSABLE_VERSION_GREEN` stops every verb but `help` and `ca`, whatever the image, with a message
   naming the key and saying to delete the line. This includes an install that builds locally and
   named its tag in `.env`, and an `.env` brought back by `restore` from an archive taken before
   this change.
6. **When the checks run.** Behaviors 3 to 5 stop the verb before any Docker call other than the
   `docker compose version --short` check every verb starts with: no pull, build, `run`, `exec` or Compose
   command that changes or starts anything.
7. **Locally built images.** With any other `SENSABLE_IMAGE`, the tag is the shell's
   `SENSABLE_VERSION`, else `local`; the e2e runners and the local suite keep setting it in the
   shell. Only `.env` stops being read for it.
8. **One version for both colors.** `compose.yaml` drops `SENSABLE_VERSION_BLUE` and
   `SENSABLE_VERSION_GREEN`; both colors' images are `${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}`.
   `require_version` in `./sensable` goes: a registry image always has a version or stops.
9. **Upgrading and going back.** Upgrading is: check out the new release's tag, then `standup`,
   `setup`, `cutover` and `retire` (or `up` in place). Going back after `retire` to a release with
   this change is: check out its tag, then `up`. Going back to v0.4.0 or earlier is: check out its
   tag, then `SENSABLE_VERSION=<that version> ./sensable up`, since that release's CLI reads the
   version from the shell or `.env`.
10. **Docs.** README's "Prebuilt images" section, `.env.example`, the CHANGELOG, and a
    superseded-in-part note at the top of each amended document. The CHANGELOG's entry tells every
    install that sets `SENSABLE_VERSION` in `.env` to delete the line, and says that a published
    image now needs the checkout at a release tag.

## Acceptance criteria

1 to 5 through `tests/ci/test_sensable.py` and `app/tests/test_cli.py`, against the fake `docker`,
in a scratch git repository tagged for the test.

1. With a registry `SENSABLE_IMAGE` in `.env` and `HEAD` tagged `v1.0.0`: `standup` pulls and
   starts the color, and `up` runs Compose, each with `SENSABLE_VERSION=1.0.0` in Compose's
   environment; `setup` pulls and runs `<image>:1.0.0`. Tagged `v1.0.0-rc.1` only, the same with
   `1.0.0-rc.1`. Tagged both, `1.0.0`.
2. With a registry image and `HEAD` tagged `v1.0.0-rc.1` and `v1.0.0-rc.2`, untagged, tagged only
   with a tag `release-check` would refuse (`v1.0`), or in a directory that is not a git checkout:
   `standup`, `setup` and `up` each stop with the message of behaviors 2 or 3, and no pull, build,
   `run` or `compose up` happens.
3. With a registry image, `HEAD` tagged, and `SENSABLE_VERSION` in the shell: `standup`, `setup` and
   `up` each stop with a message naming `SENSABLE_VERSION`, and no pull, build, `run` or `compose up`
   happens.
4. With `SENSABLE_VERSION`, `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` in `.env`, with a
   registry image and without: `status`, `setup`, `standup` and `up` each stop with a message naming
   that key, and the only Docker call is `compose version --short`.
5. With a non-registry image, the tag is the shell's `SENSABLE_VERSION`, else `local`: the existing
   tests of build, `-previous` tag naming, setup and check, with the variable moved from `.env` to
   the shell.
6. `compose.yaml` names neither `SENSABLE_VERSION_BLUE` nor `SENSABLE_VERSION_GREEN` (a textual
   property of the file, checked as text).

## In scope

The behaviors above, their tests, the removal of `require_version` and of the tests it alone
served (a published image without a version is refused; the shell wins over `.env`), `.env.example`,
README, CHANGELOG, and the superseded-in-part notes.

## Out of scope

* Which tag a locally built image gets, and its `VERSION` build argument (still
  `${SENSABLE_VERSION:-0.0.0}`).
* Refusing a release-tag checkout with local changes.
* Changing the owner's live install: deleting `SENSABLE_VERSION` from its `.env` and checking out
  the release tag are deploy steps after the merge, not code.

## Deferred

None.

## Assumptions

* The tag is read with `git tag --points-at HEAD`, filtered by the same pattern as
  `.github/release-check`; `./sensable` already runs git on every verb, for `SENSABLE_REVISION`.
* Behavior 3 applies to every verb but `help` and `ca`, `status`, `logs` and `down` included, rather
  than only to those that pull or start the app: one rule, and the fix is one `git checkout`.
  `docker compose` run by hand is unaffected.
* A shell `SENSABLE_VERSION` is refused for a registry image rather than ignored, and `.env` keys
  are refused rather than ignored, so a leftover setting is visible rather than silently overridden.
* `help` and `ca` use no image (they run only the `docker compose version --short` check), so
  they are not held to behaviors 1 to 5.
* `setup.py` keeps knowing the three keys (`CORE_KEYS`), since `./sensable` names them.
