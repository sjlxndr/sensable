<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: a consistent backup of a running stack, and a restore that only restores

Status: draft

## Requirement

Issues #245 and #246: step 1 of the release-readiness list (#266), both under its heading "Must
fix before going public".

`./sensable backup` must produce an archive that restores to a working stack even when it was
taken while the stack was running and writing. `./sensable restore` must put back exactly what a
backup holds: nothing outside the paths a backup writes, no links, no owners or special modes from
the archive, and no stale files left beside the restored ones.

## Audience

Whoever implements or reviews this change, and later whoever changes what `./sensable` keeps
under `data/`. It says what the archive holds, how each live database gets into it consistently,
and what `restore` refuses. Operators read the result in
[hardware-day.md, Backups](../hardware-day.md#8-backups), which this change updates.

**Constraints that pull against each other:**

- *A consistent copy* versus *the stack stays up*: stopping every writer for the whole archive is
  the simplest consistent backup, and an outage on every nightly cron run. Resolved by copying each
  database through its own running container (below), and pausing only Zigbee2MQTT, only while
  `data/z2m` is copied.
- *A safe restore* versus *a restore needs nothing but Docker*: the host has `tar` and Docker, not
  Python, so the archive is checked with `tar`'s own listing, not a parser of our own.
- *Keep the current data until the restore succeeds* versus *disk space*: the moved-aside copy is
  kept after success too, and the command names it so the operator deletes it once satisfied.
  Deleting it automatically would remove the only copy of the pre-restore state.

## Current behavior (main at 8d51625)

`cmd_backup` in `./sensable` stops `zigbee2mqtt`, tars `.env`, `config/sensable.yaml`, `secrets`
and `data` (less `data/pomerium/autocert`) while the app colors and `timescale` keep writing, then
`chmod 600`s the archive. `cmd_restore` asks for confirmation, runs `dc down` without the color
profiles, and runs `tar -xzf` in the checkout. No test covers either.

## Design

### Backup

1. Runs under `umask 077`; the archive is written to `<name>.partial` beside its final name and
   renamed only once complete, so a failed backup leaves no archive that looks whole.
2. Assembles the archive's tree in a staging directory under `backups/`, removed on exit whatever
   the outcome. Everything but the three pieces below is copied as files, as today.
3. **SQLite** (`data/app/sensable.db`, present when the stack does not use TimescaleDB): if an app
   color is running, the copy is made through it with SQLite's online backup API
   (`sqlite3.Connection.backup`), which reads one consistent snapshot while the app keeps writing
   in WAL mode. The archive then holds a single `sensable.db` and no `-wal` or `-shm`. If no color
   is running, nothing writes, and the files are copied as they are.
4. **TimescaleDB** (`data/postgres`): if `timescale` is running, the copy is
   `pg_basebackup -Ft -D - -X fetch` through `docker compose exec`, which streams a consistent
   physical copy of the data directory, WAL included, while the server keeps running. It is
   unpacked as `data/postgres/pgdata`, so a restore is still a plain file restore and starts with
   crash recovery from the copied WAL. If `timescale` is not running, the files are copied as they
   are. A physical copy, not `pg_dump`, so the archive restores on the same image without a
   separate load step.
5. **Zigbee2MQTT** (`data/z2m`): if it is running it is stopped, `data/z2m` alone is copied, and it
   is started again, also when the copy fails.
6. Which services are running is read with the color profiles and the operator's profiles active,
   as `down` does, so `app-blue`, `app-green`, `timescale` and `zigbee2mqtt` are all seen.

### Restore

1. **Check before changing anything.** The archive is listed with `tar`. Every member must be
   `.env`, `config/sensable.yaml`, `config`, `secrets`, `data`, or a path under `secrets/` or
   `data/`; no member may hold a `..` component or start with `/`; every member must be a regular
   file or a directory (no symbolic or hard links, devices or FIFOs); and no member may carry a
   setuid, setgid or sticky bit. A listing that fails (not a gzip tar, truncated) also refuses. A
   refusal names the first offending member and changes nothing: no prompt, no `down`.
2. The existing confirmation prompt, then `down` with the color profiles active, as the `down`
   verb does.
3. The current `.env`, `config/sensable.yaml`, `secrets/` and `data/`, those that exist, are moved
   into `backups/restore-previous-<timestamp>/`.
4. The archive is extracted under `umask 077` with `--no-same-owner --no-same-permissions`, so
   every file belongs to the user running the command (then handed to the stack's user under sudo,
   as today) and no mode comes from the archive.
5. If extraction fails, whatever it wrote to those four paths is removed and the moved-aside copies
   are put back, and the command fails naming the archive. If it succeeds, the command prints the
   moved-aside directory and says to delete it once the restored stack is confirmed.

## Threat model

- **What crosses the boundary:** the archive given to `restore`. It is usually the operator's own,
  but it has been stored off the host, possibly copied by hand, and may be mistaken or altered.
  `restore` is written to run under sudo, so whatever it extracts lands as root.
- **Who controls it:** whoever could write to the place the archive was kept.
- **What must be refused:** a member outside `.env`, `config/sensable.yaml`, `secrets/` and
  `data/` and those directories' own entries (it could replace `./sensable`, `compose.yaml` or
  source); a path escaping the checkout; a link, which could point an extracted path outside the
  checkout; a device or FIFO; a setuid, setgid or sticky bit; and an owner or mode taken from the
  archive. Criteria 6 and 10 are these refusals, each with a test.
- Dependency and secret scanning: the repository has no pull request CI; the local suite, which
  attests every merge, runs gitleaks, `pip-audit`, `npm audit` and grype. Nothing to file.

## In scope

Acceptance criteria. Each has a test; the *round-trip* ones run real Docker (below).

1. **Round trip on SQLite**: with an app color running and writing in WAL mode, and Zigbee2MQTT
   running, `backup` writes an archive; after `data/` is wiped and `restore` run, the restored
   `sensable.db` passes `PRAGMA integrity_check` and holds every row written before the backup
   began, and `data/z2m` holds the network key.
2. **Round trip on TimescaleDB**: the same with `timescale` running and writing; after restore the
   server starts on the restored `data/postgres` and holds every row written before the backup
   began.
3. Zigbee2MQTT is stopped only around the copy of `data/z2m` and is running again when `backup`
   ends, including when the copy fails.
4. With nothing running, `backup` copies the database files as they are.
5. The archive and the staging directory are never readable by other users, a failed backup
   leaves neither an archive nor a `.partial`, and the staging directory is gone afterwards.
6. `restore` refuses, changing nothing and running no `docker` command, an archive holding: a
   member outside the allowed paths (`sensable`, `compose.yaml`, `config/other.yaml`); a `..`
   component; an absolute path; a symbolic link; a hard link; a character device; a FIFO; a
   setuid file; a sticky directory; and a file that is not a gzip tar.
7. A successful `restore` leaves no file in `data/` that the archive does not hold, keeps the
   previous tree in `backups/restore-previous-<timestamp>/`, and names it.
8. A `restore` whose extraction fails puts the previous tree back unchanged.
9. `restore` runs `down` with the color profiles active.
10. The extracted files carry no owner or mode from the archive: a member stored `0777`, or
    owned by another uid, comes back with no group or other permission bits, owned by the user
    running the command.

The round-trip tests live in `tests/ci/`, which the local suite runs, and run `./sensable` against
real Docker on a small Compose file whose services carry the real ones' names, profiles, mount
points and user: the app colors and Zigbee2MQTT are stood in by `python:3.13-slim` (the app
image's base), and `timescale` is the image `compose.yaml` ships. A companion test reads the real
`compose.yaml` and asserts the mounts and `PGDATA` the stand-in copies, so the two cannot drift
apart unnoticed.

## Out of scope

- Encrypting the archive, or moving it off the host: the operator's tool does that
  (hardware-day.md).
- A backup taken during a `cutover` (`active_color` neutral): either color's copy is consistent,
  and nothing here changes the cutover.
- Backing up as part of `cutover` (#233).
- Keeping `backups/` out of the Docker build context (#253).
- Restoring across a TimescaleDB major-version change: a physical copy restores on the image that
  made it.
- Pruning old archives or old `restore-previous-*` directories.

## Deferred

(none yet)

## Assumptions

- The online SQLite copy runs in the running app color's own image (`python` is on its path), so
  the host needs no SQLite or Python.
- `pg_basebackup` connects over the container's local socket as the configured role, which the
  image's `pg_hba.conf` trusts for replication (checked against
  `timescale/timescaledb:2.32.1-pg17`).
- The host's `tar` is GNU tar. The README asks for a Linux host; the Debian-family systems that
  covers, Raspberry Pi OS included, ship it.
- Archives made before this change hold the same member paths, so `restore` accepts them.
