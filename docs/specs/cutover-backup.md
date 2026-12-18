<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: cutover backs up before a migration

Status: implemented (PR #342)

Amends [blue-green-standup.md](blue-green-standup.md): the pre-migration backup it deferred is
taken here, by `cutover`, when the target will migrate or cannot tell.

Amended by [standup-keeps-previous-image.md](standup-keeps-previous-image.md): `standup` tags the
image the old color runs as `<image>-previous`, so Behavior 5's way back is a retag of it rather than
a rebuild.

## Audience

The operator running `./sensable cutover`, and whoever next changes `cmd_cutover` or `cmd_backup`
in `./sensable`. They use it to know when a cutover writes a backup, how to skip it, and what the
archive gives back.

## Requirement

A migration runs when the target color promotes, inside `cutover` (blue-green-standup.md,
Migrations and rollback). The transactional-DDL hook rolls back a migration that is killed, but not
one that applies cleanly and is itself wrong: the schema it leaves is the one every later run sees,
and a `cutover` back runs the old code on it. An archive taken just before the migration is the way
back from that (issue #233). `./sensable backup` makes one, but only when the operator remembers to
run it.

## Behavior

1. **A cutover whose target will migrate backs up first.** Before the quiesce, `cmd_cutover` asks
   the target `sensable migration-pending`, the question `standup` already asks. When it answers
   `pending` (a database behind the image, or a fresh one), the cutover prints `migration pending
   for <target>: backing up first`. When the question fails, it prints `could not check migrations
   for <target>: backing up first`. Either way it then runs the backup, `cmd_backup`, the function
   `./sensable backup` runs, in a subshell while the old color is still active. The quiesce starts
   only after the archive is written.
2. **A target that will not migrate takes no backup.** On `current` or `ahead` the cutover goes
   straight to the quiesce, as it does today.
3. **A failed backup stops the cutover before the quiesce.** Any step of the backup that fails
   stops it, not only the ones that call `die`: the subshell is a bare statement under the script's
   errexit, never on the left of `||` or inside a condition, and `cmd_cutover` is not called from
   one either. `cutover` exits non-zero with the backup's error. The old color is still active and
   the ingress still serves it.
4. **`SENSABLE_CUTOVER_BACKUP=0` skips it.** With `0` the cutover asks nothing and backs up
   nothing. The default is `1`. Any other value is refused by the first check in `cmd_cutover`,
   before it starts or asks any container, with a message naming the variable.
5. **The archive is an ordinary backup of the database before the migration.** It lands in
   `backups/` like any other, and `restore` takes it. Its `data/deploy/active_color` names the old
   color (or `none` after an interrupted cutover, which `up` recovers from the archive's ingress
   config), so `restore` and then `up` starts the old color on that database. It starts the old
   color's code only while the old color's image is still tagged: by default both colors share one
   tag (`SENSABLE_VERSION`, compose.yaml), which `standup` rebuilt for the new code, so the way back
   is to retag the `<image>-previous` that `standup` kept (standup-keeps-previous-image.md) before
   `up`. Where there is none, it is to check out the release the old color ran and
   `./sensable build` before `up`.

## In scope

* Behaviors 1 to 5, in `cmd_cutover` in `./sensable`.
* A sentence in the README's upgrade paragraph ("`build`, then `up`, upgrades in place") naming the
  backup, `SENSABLE_CUTOVER_BACKUP=0`, and the way back of Behavior 5.
* An amendment line in blue-green-standup.md.
* Two switches in the fake `docker` of `tests/ci/test_sensable.py`: `migration-pending` failing,
  and `compose ps --services --status running` failing. `FAKE_MIGRATION` already answers `ahead`.

### Acceptance criteria

1. With the target answering `pending`, `cutover` prints `migration pending for green: backing up
   first`, writes one archive under `backups/` whose `data/deploy/active_color` names the old color,
   and completes to the target. Every `docker` call the backup makes comes before the first call
   made while `active_color` reads `none`.
2. With the target's `migration-pending` failing, `cutover` prints `could not check migrations for
   green: backing up first` and writes the archive too.
3. With the target answering `current`, and again `ahead`, `cutover` writes no archive and
   completes to the target.
4. With the target answering `pending` and the backup's `docker compose ps --services --status
   running` failing (a step that calls no `die`, so only errexit stops it), `cutover` exits
   non-zero, `data/deploy/active_color` still names the old color, the ingress config still names
   it, and no color was asked its role while `active_color` read `none`.
5. With `SENSABLE_CUTOVER_BACKUP=0` and the target answering `pending`, `cutover` asks no
   `migration-pending`, writes no archive and completes to the target. With
   `SENSABLE_CUTOVER_BACKUP=no`, `cutover` exits non-zero with a message naming the variable, and
   its only `docker` call is the script's own `compose version --short`.

## Out of scope

* A backup on every cutover. Only a migration changes what a `cutover` back runs against.
* Pruning old archives. `backup` keeps every archive it writes, as it does when run by hand.
* Restoring automatically when a cutover aborts. An abort returns to the old color on a schema
  that is either rolled back or fully migrated, never half applied (blue-green-standup.md,
  Migrations and rollback), so it needs no restore; an archive is for a migration found wrong
  later.
* `standup` and `up`. `standup` changes no schema. `up` upgrades in place, and the forward-only
  release it serves is already "backup and `up` in place" (AGENTS.md, Repo rules).

## Deferred

None.

## Assumptions

* The backup runs before the quiesce, not after it. The old color is still active then, so `backup`
  takes its usual online snapshot through it, and the write outage the quiesce opens is not
  lengthened by the backup. The restore point is that snapshot: readings written after it, while
  the backup compresses and the cutover promotes, are not in the archive.
* `backup` stops Zigbee2MQTT while it copies `data/z2m`, as it does when run by hand, so a cutover
  that backs up pauses Zigbee for that copy.
* A failed `migration-pending` backs up, since a backup that was not needed costs disk and time and
  a missing one costs the way back.
* `cmd_backup` runs in a subshell rather than as a child `./sensable backup`, so it skips the
  script's preamble and shares the cutover's settings; the subshell keeps its EXIT trap and `umask`
  out of the rest of the cutover.
* Each archive needs room for a staging copy and the compressed file in `backups/`. A full disk
  fails the backup and so blocks the cutover; `SENSABLE_CUTOVER_BACKUP=0` lets it through.
* The opt-out is an environment variable, like `SENSABLE_CUTOVER_TIMEOUT` and
  `SENSABLE_QUIESCE_TIMEOUT`.
