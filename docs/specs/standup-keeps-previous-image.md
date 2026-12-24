<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: standup keeps the previous image

Status: implemented (PR #345)

Amends [cutover-backup.md](cutover-backup.md) and [blue-green-standup.md](blue-green-standup.md):
`standup` tags the image the active color runs before it builds, so the way back from a wrong
migration needs no rebuild.

Superseded in part by [version-from-checkout.md](version-from-checkout.md): the version in the
`-previous` tag's name comes from the shell for a locally built image, or the checkout's release
tag for a published one, never from `.env`; the per-color version variables are gone.

## Audience

The operator going back after a migration turned out wrong, and whoever next changes `cmd_standup`
in `./sensable`. They use it to know which tag holds the old code and how to run it again.

## Requirement

Both colors' images default to one tag, `${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}`
(compose.yaml), and `standup` rebuilds it for the new code. The old color keeps running because its
container holds the old image by ID, but once that container is gone (`retire`, or `restore`, which
runs `docker compose down`), nothing names the old image. So `restore` of the archive a cutover took
before a migration (cutover-backup.md), followed by `up`, starts the new code on the old database,
and the way back today is to check out the old release and rebuild it, which takes minutes and needs
the network (issue #343).

The owner chose, 2026-12-18, a single `previous` tag that `standup` moves, over a tag per color.

## Behavior

1. **`standup` tags the active color's image before it builds.** `cmd_standup` finds the active
   color's container by its Compose labels (project, service `app-<active>`, and not a one-off
   `docker compose run` container), running or stopped, reads the image ID that container runs, and
   tags it `<image>-previous`, where `<image>` is the app image as `./sensable` names it (`image()`:
   `SENSABLE_IMAGE` and `SENSABLE_VERSION` from the environment, else `.env`, else `sensable` and
   `local`). By default that is `sensable:local-previous`. It prints `tagged app-<active>'s image
   as <image>-previous`. This happens before `docker compose build`, and a failed step (the lookup,
   the `inspect` or the `tag`) stops the standup before the build.
2. **With no container for the active color, it tags nothing.** It prints `app-<active> has no
   container; <image>-previous left as it was` and carries on with the standup. That is the case
   after `./sensable down`.
3. **The way back is a retag.** After `restore` of a cutover's pre-migration archive,
   `docker tag sensable:local-previous sensable:local` and then `up` start the old color's code on
   the restored database. The tag holds the image the active color ran at the last `standup`, which
   is the old color of the cutover that followed it, so the way back lasts until the next
   `standup`: that one moves the tag to the image of the color then active. The retag applies to the
   shared tag; with `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` set, that color runs its own
   tag, which the operator retags instead.
4. **The local suite removes the tag its e2e run leaves.** The suite's e2e stack runs a `standup`
   with `SENSABLE_VERSION=suite-<sha>`, so it leaves `sensable:suite-<sha>-previous`; the suite's
   cleanup removes it beside `sensable:suite-<sha>`.

## In scope

* Behaviors 1 and 2, in `cmd_standup` in `./sensable`.
* Behavior 3 in the README's upgrade paragraph, replacing its "check out the release the old color
  ran and `./sensable build`" as the first way back, which stays for when no tag exists.
* Behavior 4, in `cleanup` in `.github/local-suite`.
* Amendment lines here in cutover-backup.md (Behavior 5, and its Deferred bullet for #343) and
  blue-green-standup.md.
* In the fake `docker` of `tests/ci/test_sensable.py`: answers for the label query, `inspect` and
  `tag`, a switch for a color with no container, and ones for a failing `inspect` and `tag`.
* A test of the suite's `cleanup` in `tests/ci/test_docs_only.py`, whose fake `docker` already logs
  every call.

### Acceptance criteria

1. With blue active and its container on image `sha256:img-blue`, `standup green` runs
   `docker tag sha256:img-blue sensable:local-previous` before `compose build app-green`, prints
   `tagged app-blue's image as sensable:local-previous`, and completes.
2. With `SENSABLE_IMAGE=myimg` and `SENSABLE_VERSION=v9` in `.env`, the tag is `myimg:v9-previous`.
3. With no container for app-blue, `standup green` runs no `docker tag`, prints `app-blue has no
   container; sensable:local-previous left as it was`, and completes.
4. With `docker tag` failing, `standup green` exits non-zero and makes no `compose build` call.
   With `docker inspect` failing, likewise.
5. With a one-off container of app-blue present, the lookup still names only the stack's own
   container: the fake answers the label query only when it excludes one-off containers.
6. `.github/local-suite`, run against a fake `docker` on a docs-only head, calls
   `docker image rm sensable:suite-<sha>-previous` in its cleanup, `<sha>` being the head's short
   commit.

## Out of scope

* A tag per color, or more than one previous image. One release back is the case a cutover's
  backup restores to, and only until the next `standup`.
* Doing the retag in `./sensable` (a `restore` or `up` that picks `previous` by itself). `restore`
  cannot tell whether the archive predates a migration, and the retag is one command.
* A `standup` that runs an existing image without building, for a `cutover` back after `retire`.
  That path stays "check out the old release and `standup`", a deploy of the old code.
* Pruning images. A `docker image prune -a` removes the tag's image once no container runs it, and
  the way back is then a rebuild again.

## Deferred

None.

## Assumptions

* The tag is named after the app image (`<image>-previous`) rather than a fixed `sensable:previous`,
  so a run with its own `SENSABLE_VERSION` (the e2e runners' `e2e`, the suite's `suite-<sha>`)
  never moves the operator's `sensable:local-previous`.
* A by-hand `make e2e` leaves `sensable:e2e-previous` beside the `sensable:e2e` it already keeps.
* The container is found by its Compose labels, as `remove_legacy_app` finds the old `app`, so the
  lookup does not depend on which profiles `standup` enables.
* `SENSABLE_VERSION_BLUE` and `SENSABLE_VERSION_GREEN` do not change the tag's name: it follows
  `image()`, as setup's image does.
* Disk use grows by at most one image: the old image used to become dangling once its container
  went, which a plain `docker image prune` reclaims, and the tag now keeps it past that.
* The lookup's and `inspect`'s outputs are assigned outside `local`, and `cmd_standup` is called as a
  bare statement, so errexit stops the standup at a failed one.
