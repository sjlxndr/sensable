<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the published image's version comes from the checkout

Status: draft

Amends [release-images.md](release-images.md), [standup-keeps-previous-image.md](standup-keeps-previous-image.md),
[blue-green-standup.md](blue-green-standup.md) and [transports.md](transports.md) criterion 35:
`.env` no longer names the app image's version.

## Audience

The operator installing or upgrading from a published image, and whoever next changes how
`./sensable` or `compose.yaml` names the app image. They use it to know where the version comes
from and what to do with an `.env` that still sets it.

Constraints that pull against each other:

* The version must not be settable, yet the e2e runners and the local suite name their own builds
  (`e2e`, `suite-<sha>`) through `SENSABLE_VERSION` so that a run never overwrites the operator's
  image. Resolved: those are tags for locally built images, which keep reading the shell variable;
  only a published image's version is fixed by the checkout.
* Blue/green lets the old color keep running the old release, which looks like it needs a version
  per color. It does not: the old color's container holds its image by ID and is not recreated by
  `standup` or `cutover`, so per-color version variables add a setting without a use.

## Requirement

An install that runs the published image sets `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and
`SENSABLE_VERSION=<version>` in `.env`, and must also check out that version's tag, because
`compose.yaml` and `./sensable` come from the checkout. The version is written twice, once by hand,
and nothing stops the two from disagreeing: one release's compose file and CLI then run against
another release's image. The checkout already states its version in `app/pyproject.toml`, which
`.github/release-check` holds equal to the release tag. The owner asked, 2026-12-24, that the
version come from the distribution rather than from configuration.

## Behavior

1. **The checkout's version.** When `SENSABLE_IMAGE` names a registry (`registry_image` in
   `./sensable`, unchanged), every `./sensable` verb uses the `version` in the checkout's
   `app/pyproject.toml` as the app image's tag, and exports it as `SENSABLE_VERSION` before it runs
   Compose, so `compose.yaml` interpolates the same tag. A checkout of `v0.4.0` pulls and runs
   `ghcr.io/sjlxndr/sensable:0.4.0`.
2. **Not settable for a published image.** With a registry image, a `SENSABLE_VERSION` set in the
   shell stops the verb before Compose or Docker runs, with a message saying the version comes from
   the checkout.
3. **Not in `.env` at all.** An `.env` that sets `SENSABLE_VERSION`, `SENSABLE_VERSION_BLUE` or
   `SENSABLE_VERSION_GREEN` stops every verb before Compose or Docker runs, with a message naming
   the key and saying to delete the line. This covers an `.env` brought back by `restore` from an
   archive taken before this change.
4. **Locally built images are unchanged.** With any other `SENSABLE_IMAGE`, the tag is the shell's
   `SENSABLE_VERSION`, else `local`, as before; the e2e runners and the local suite keep setting it
   in the shell.
5. **One version for both colors.** `compose.yaml` drops `SENSABLE_VERSION_BLUE` and
   `SENSABLE_VERSION_GREEN`; both colors' images are `${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}`.
   Upgrading is: check out the new release's tag, then `standup`, `setup`, `cutover` and `retire`
   (or `up` in place). Going back after `retire` is: check out the old release's tag, then `up`.
6. **Docs.** README's "Prebuilt images" section, `.env.example` and the CHANGELOG describe the
   above; the CHANGELOG's entry tells an existing install to delete its `SENSABLE_VERSION` line.

## Acceptance criteria

All through `tests/ci/test_sensable.py` and `app/tests/test_cli.py`, against the fake `docker`.

1. With a registry `SENSABLE_IMAGE` in `.env` and a checkout whose `app/pyproject.toml` says
   `version = "1.0.0"`, `standup` pulls and starts the color with `SENSABLE_VERSION=1.0.0` in
   Compose's environment, and `setup` pulls and runs `<image>:1.0.0`.
2. With a registry image and `SENSABLE_VERSION` in the shell, `standup` and `setup` stop with a
   message naming `SENSABLE_VERSION`, and no pull, build, `run` or `compose up` happens.
3. With `SENSABLE_VERSION`, `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` in `.env`, `status`,
   `setup` and `standup` each stop with a message naming that key, and Docker is not called.
4. With a non-registry image, the tag is the shell's `SENSABLE_VERSION`, else `local` (the existing
   tests of build, `-previous` tag naming, setup and check, with the variable moved from `.env` to
   the shell).
5. `compose.yaml` names neither `SENSABLE_VERSION_BLUE` nor `SENSABLE_VERSION_GREEN`, and
   `docker compose config` with `SENSABLE_VERSION=1.0.0` gives both colors the image tag `1.0.0`.

## In scope

The behaviors above, the tests, `.env.example`, README, CHANGELOG, and a superseded-in-part note at
the top of each amended spec.

## Out of scope

* Which tag a locally built image gets, and its `VERSION` build argument (still
  `${SENSABLE_VERSION:-0.0.0}`).
* Checking that the checkout is at a release tag. A checkout of `main` between releases holds the
  last release's version and pulls that image, as an `.env` naming it would have.
* Removing `SENSABLE_VERSION` from the owner's live `.env`: a deploy step after the merge, not code.

## Deferred

None.

## Assumptions

* The version is read from `app/pyproject.toml` with one `sed` over its `version = "..."` line; the
  file has one such line, under `[project]`.
* A shell `SENSABLE_VERSION` is refused for a registry image rather than ignored, so a leftover
  export is visible rather than silently overridden.
* `.env` setting the variables is refused rather than ignored, for the same reason: Compose would
  otherwise still read a per-color key from `.env`.
* The refusal covers every verb, including those that do not call `ensure_files`, because each runs
  Compose, which reads `.env` itself.
