<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: a cutover brings `pomerium-render` onto the image setup runs

Status: draft (issue #340)

Amends [blue-green-standup.md](blue-green-standup.md)'s
[cutover](blue-green-standup.md#handoff).

## Audience

The operator running `./sensable cutover`, and whoever next changes `config_text` in
`app/src/sensable/pomerium.py`. They use it to know which code renders Pomerium's config after a
deploy, and what a cutover does to the renderer.

## Requirement

`pomerium-render` runs the app image (`${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}` in
`compose.yaml`) and rewrites `data/pomerium/config.yaml` whenever it differs from what its own
`config_text` renders. `setup` writes the same file from the same function, run in the image that
`image()` in `./sensable` names, which is that same tag. A blue/green deploy rebuilds and restarts only
`app-<color>`: `cmd_standup` deliberately leaves the renderer alone, and `cmd_cutover` never touches
it. So the renderer keeps running the image it was created from, and once a release changes
`config_text`, setup and the renderer write different files and the renderer writes the old one back
on each users-list change (issue #340).

## Behavior

1. **After the switch, the renderer is brought up to date.** Once step 3 of the cutover (the ingress
   switch, `set_ingress_color`) succeeds, `cmd_cutover` runs `docker compose up -d --no-deps
   pomerium-render`. Compose recreates the container when the tag now names a different image than
   the one it was created from, and leaves a running one alone when it does not.
2. **The image is setup's, not the target color's.** The renderer and setup both write
   `config.yaml` with `config_text`, so they must run the same code; that is the tag `image()` and
   the renderer's `image:` both name. `SENSABLE_VERSION_BLUE` and `SENSABLE_VERSION_GREEN` select only
   the app containers' images and play no part here. On a cutover back to an older color, the
   renderer therefore stays on the newest image, as setup does.
3. **A failure here does not undo the cutover.** Traffic has already moved and the target is the
   only writer, so a failed `up` neither aborts nor moves anything back. `cmd_cutover` exits nonzero
   with a message that says the cutover completed, the renderer was not updated, and the command to
   retry (`docker compose up -d pomerium-render`).
4. **An aborted cutover leaves the renderer alone**, whichever step aborted (the target never
   promoting, or the ingress reload failing). Nothing moved, so nothing needs updating.
5. **`standup` still leaves the renderer alone.** A standup changes nothing live; the cutover is the
   commit point.

## In scope

- `cmd_cutover` in `./sensable`, Behaviors 1, 3 and 4.
- Tests in `tests/ci/test_sensable.py` against its fake `docker`.
- The "Amended by" line in `blue-green-standup.md`, the comment in `cmd_standup`, the `cutover`
  row of README.md's command table, and a CHANGELOG entry under Fixed.

### Acceptance criteria

1. A successful cutover runs `compose up -d --no-deps pomerium-render`, after the ingress reload.
   (Falsified by a cutover that completes without it, or runs it before the reload.)
2. A cutover that aborts because the target never promotes, and one that aborts on a failed ingress
   reload, never run it.
3. When that `up` fails, the cutover exits nonzero, `active_color` and the ingress config still name
   the target, and the message names the retry command.
4. `standup` runs no command naming `pomerium-render`.

## Out of scope

- A renderer per color, or running the renderer on the target color's image (Behavior 2 says why).
- Recreating Pomerium itself: its config file changes in place, and Pomerium reloads it.
- `./sensable up`: its `docker compose up -d --remove-orphans` already recreates every service whose
  tag moved.
- `retire`: it removes the old color only.

## Deferred

None.

## Assumptions

- `docker compose up -d --no-deps <service>` recreates a running container whose tag now names a
  different image, and otherwise reports it `Running` and leaves it. Checked on 2026-12-17 against
  this host's Compose with a scratch project: unchanged tag, `Running`; retagged, recreated on the new
  image.
- Under `lan-only` and `jwt-header`, `render-pomerium` returns 0 at once and the container stays
  exited (`restart: on-failure`). Bringing it up there starts it, it exits 0 again, and nothing
  changes; `up -d` reports success either way.
- The deploy that found this (2026-12-17) needs no catch-up step: the next cutover updates the
  renderer, and today's config is the same under either image (issue #340).
