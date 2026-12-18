<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: cutover backs up before a migration

Status: draft

Amends [blue-green-standup.md](blue-green-standup.md): its Deferred pre-migration backup is taken
here, by `cutover`, when the target will migrate.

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
   `pending`, or the question fails, the cutover prints `migration pending for <target>: backing
   up first` and runs `./sensable backup` while the old color is still active. The quiesce starts
   only after the archive is written.
2. **A target that will not migrate takes no backup.** On `current` or `ahead` the cutover goes
   straight to the quiesce, as it does today.
3. **A failed backup stops the cutover before the quiesce.** Any step of the backup that fails
   stops it, not only the ones that call `die`: the backup runs under the script's errexit, never
   on the left of `||` or inside a condition. `cutover` exits non-zero with the backup's error. The
   old color is still active and the ingress still serves it.
4. **`SENSABLE_CUTOVER_BACKUP=0` skips it.** With `0` the cutover asks nothing and backs up
   nothing. The default is `1`. Any other value is refused first, before the cutover runs any
   `docker` command, with a message naming the variable.
5. **The archive is an ordinary backup.** It lands in `backups/` like any other, and `restore` takes
   it. Its `data/deploy/active_color` names the old color, so `restore` and then `up` runs the old
   color on the database as it was before the migration.

## In scope

* Behaviors 1 to 5, in `cmd_cutover` in `./sensable`.
* The README's upgrade paragraph, and an amendment line in blue-green-standup.md.

### Acceptance criteria

1. With the target answering `pending`, `cutover` writes one archive under `backups/` whose
   `data/deploy/active_color` names the old color, prints `migration pending for green: backing
   up first`, and completes to the target.
2. With the target's `migration-pending` failing, `cutover` writes the archive too.
3. With the target answering `current`, and again `ahead`, `cutover` writes no archive and
   completes to the target.
4. With the target answering `pending` and the backup's `docker compose ps` failing (a step that
   calls no `die`, so only errexit stops it), `cutover` exits non-zero,
   `data/deploy/active_color` still names the old color, the ingress config still names it, and no
   color was asked its role under the neutral value.
5. With `SENSABLE_CUTOVER_BACKUP=0` and the target answering `pending`, `cutover` asks no
   `migration-pending`, writes no archive and completes to the target. With
   `SENSABLE_CUTOVER_BACKUP=no`, `cutover` exits non-zero with a message naming the variable and
   runs no `docker compose` command.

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
  lengthened by the backup. Readings written between the archive and the migration, seconds apart,
  are not in it.
* `backup` stops Zigbee2MQTT while it copies `data/z2m`, as it does when run by hand, so a cutover
  that backs up pauses Zigbee for that copy.
* A failed `migration-pending` backs up, since a backup that was not needed costs disk and time and
  a missing one costs the way back.
* `backup` runs in a subshell, so its EXIT trap and `umask` do not carry into the rest of the
  cutover.
* The opt-out is an environment variable, like `SENSABLE_CUTOVER_TIMEOUT` and
  `SENSABLE_QUIESCE_TIMEOUT`.
