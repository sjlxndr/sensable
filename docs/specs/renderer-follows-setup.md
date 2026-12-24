<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: setup brings `pomerium-render` onto the image it ran

Status: implemented (PR #341)

Amends [blue-green-standup.md](blue-green-standup.md): its statement that recreating the renderer on
a new image does not change Pomerium's config holds only while that image's `config_text` renders
the same file; this spec decides when such a change takes effect.

Superseded in part by [version-from-checkout.md](version-from-checkout.md): the per-color
version variables this spec mentions are gone.

## Audience

The operator running `./sensable setup`, `up`, `standup` and `cutover`, and whoever next changes
`config_text` in `app/src/sensable/pomerium.py`. They use it to know which code renders Pomerium's
config after an upgrade, and which command makes a change to it take effect.

## Requirement

`pomerium-render` runs the app image (`${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}` in
`compose.yaml`). Under the `pomerium` verifier, every 2 s (`run` in `pomerium.py`) it renders
`data/pomerium/config.yaml` with its own `config_text` and rewrites the file whenever it differs
(`render_once`). `./sensable setup` writes the same file from the same function, run in the image
`image()` in `./sensable` names, which is that same tag. Only `./sensable up` recreates the
renderer, through its `docker compose up -d`; a `setup` on its own, a `standup` and a `cutover`
leave it on the image it was created from. So once a release changes `config_text`, a `setup` on the
new image writes the new config and the old renderer writes the old one back within about 2 s, and
the new config takes effect only at the next `up` (issue #340).

## Behavior

1. **Setup brings the renderer onto its image.** After `setup` has run in `image()`, `cmd_setup`
   runs `docker compose up -d --no-deps pomerium-render` when the project has a `pomerium-render`
   container, running or stopped. Compose recreates it when the tag now names a different image than
   the one it was created from, or when its service definition in `compose.yaml` changed, starts it
   when it is stopped, and otherwise leaves it running. From then on setup and the renderer run the
   same `config_text`, so nothing writes setup's config back.
2. **No container, nothing created.** A first `setup`, before any `up`, finds no renderer container
   and creates none; the `up` that follows creates it.
3. **A failure is reported.** When that `up` fails, or the `docker compose ps` that looks for the
   renderer does, `cmd_setup` exits nonzero with Compose's error. The files setup wrote stay as
   written.
4. **A switch changes nothing in Pomerium.** `standup` and `cutover` leave the renderer alone, so
   [blue-green-standup.md](blue-green-standup.md)'s "no switch restarts Pomerium or rewrites its
   config" stays true. A release whose `config_text` renders a different file takes effect in
   Pomerium when the operator runs `setup` (or `up`, which runs it) on the new image. The blue/green
   path (`standup`, `cutover`) runs no setup, so on that path the operator runs `./sensable setup`
   once the new image is built; README.md's upgrade paragraph says so. A `cutover` back to an older
   color leaves the renderer and Pomerium on the new config, while the active app runs the older
   code.
5. **`check` changes nothing.** `cmd_check` runs setup's validations only and touches no container.

## In scope

- `cmd_setup` in `./sensable`, Behaviors 1 to 3. `cmd_up` calls `cmd_setup` before its own
  `docker compose up -d --remove-orphans`, so there the renderer is recreated a moment earlier, and a
  failed renderer `up` stops `up` before it starts anything else, as any setup failure does.
- Tests in `tests/ci/test_sensable.py`, with its fake `docker` extended to answer `compose ps -aq
  pomerium-render` (`FAKE_RENDERER`) and to fail that service's `up` (`FAKE_RENDER_FAIL`).
- The "Amended by" line in `blue-green-standup.md`; a sentence in README.md's upgrade paragraph
  (below the command table) saying a release's change to Pomerium's config takes effect at `setup`
  or `up`, so the blue/green path runs `./sensable setup` after `standup`; a CHANGELOG entry under
  Fixed.

### Acceptance criteria

1. With a renderer container present, `setup` runs `compose up -d --no-deps pomerium-render` after
   the `docker run` that runs setup. (Falsified by a setup that does not run it, or runs it first.)
2. With none present, `setup` and `up` exit 0, and `setup` runs no `compose up` naming
   `pomerium-render`.
3. When that `up` fails, `setup` exits nonzero.
4. `standup`, `cutover` and `check` run no command naming `pomerium-render`.

## Out of scope

- A renderer per color, or one that follows the active color's image (`SENSABLE_VERSION_BLUE` and
  `SENSABLE_VERSION_GREEN` select only the app containers' images).
- Recreating Pomerium itself: Pomerium reloads its config file in place.
- `restore`: it puts back files and runs no setup.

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
- An operator who moves only `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` moves neither
  setup's image nor the renderer's, so the two still agree.
- A first rollout from the pre-blue/green stack (blue-green-standup.md's "The first rollout is a
  one-time step") now gets setup's ingress-targeting config at once rather than after `up`'s full
  `docker compose up`, so Pomerium points at the ingress before `up` starts it. That falls inside
  the brief blip that section already accepts.
- The live stack on 2026-12-17 needs no catch-up: its next `setup` or `up` moves the renderer, and
  today's config is the same under either image (issue #340).
