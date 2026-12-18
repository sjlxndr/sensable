<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: a consistent backup of a running stack, and a restore that only restores

Status: implemented (PR #268)

## Requirement

Issues #245 and #246: step 1 of the release-readiness list
(`docs/release-readiness.md`, since deleted; tracking issue #266), both under its heading
"Must fix before going public".

`./sensable backup` must produce an archive that restores to a working stack even when it was
taken while the stack was running and writing. `./sensable restore` must put back exactly what a
backup holds: nothing outside the paths a backup writes, no links, no owners, special modes or
group and other permissions from the archive, and no stale files left beside the restored ones.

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
  Python, so the archive is checked by reading GNU tar's own verbose listing in a fixed form
  (Restore step 1), which keeps that reading to one field per line rather than a parser of the
  tar format.
- *Keep the current data until the restore succeeds* versus *disk space*: a backup needs room for
  a staged copy of `data/` beside the archive (about twice `data/` at its peak), and a restore
  keeps the moved-aside tree after success too, named so the operator deletes it once satisfied.
  Deleting it automatically would remove the only copy of the pre-restore state.

## Current behavior (main at 8d51625)

`cmd_backup` in `./sensable` stops `zigbee2mqtt` (looked up without the color profiles active),
tars `.env`, `config/sensable.yaml`, `secrets` and `data` (less `data/pomerium/autocert`) while the
app colors and `timescale` keep writing, then `chmod 600`s the archive. `cmd_restore` asks for
confirmation, runs `dc down` without the color profiles, and runs `tar -xzf` in the checkout,
which leaves `data/pomerium/autocert` in place because the archive never holds it. No test covers
either.

## Design

### Backup

1. Runs under `umask 077`, so the archive, the staging directory and a new `backups/` are readable
   by their owner only. The archive is written to `<name>.partial` beside its final name and
   renamed only once complete, so a failed backup leaves no archive that looks whole.
2. Assembles the archive's tree in a staging directory, `backups/.staging-<random>`. An exit
   trap, which also fires on `INT` and `TERM`, removes the staging directory and any `.partial`,
   and starts Zigbee2MQTT again if this run stopped it. Everything but the three pieces below, and
   `data/pomerium/autocert` as today, is copied as files, and as today a file that changes while it
   is read is copied mid-change; GNU tar's exit status 1 ("file changed as we read it") does not
   fail the backup, its status 2 does. Compose's progress lines for stopping and starting
   Zigbee2MQTT are held back and shown only in the error when either fails, so a successful backup
   writes nothing to standard error.
3. **SQLite** (`data/app/sensable.db`, present when the stack does not use TimescaleDB): if an app
   color is running (the active color, else the other), the copy is made inside it with SQLite's
   online backup API (`sqlite3.Connection.backup`, all pages in one step), which reads one
   consistent snapshot while the app keeps writing in WAL mode. The app containers' root file
   system is read-only, so the snapshot is written to `/data/.sensable-backup.db` (the host's
   `data/app/`), moved from there into the staging tree by the host, and removed by the exit trap
   if the run fails first. The archive then holds a single `data/app/sensable.db`, and the file
   copy skips `sensable.db`, `sensable.db-wal`, `sensable.db-shm` and the snapshot. If no color is
   running, nothing writes, and the files are copied as they are.
4. **TimescaleDB** (`data/postgres`): if `timescale` is running, the copy is
   `pg_basebackup -U <role> -c fast -Ft -D - -X fetch` through `docker compose exec -T`, with the
   role read as `compose.yaml` reads it (`SENSABLE_POSTGRES_USER`, default `sensable`). It streams a
   consistent physical copy of the data directory, WAL included, while the server keeps running;
   `-c fast` starts it with an immediate checkpoint rather than waiting for the next one. It is
   unpacked with `--no-same-owner` as `data/postgres/pgdata`, so a restore is still a plain file
   restore: the server starts by recovering from the copy's `backup_label` and WAL. If `timescale`
   is not running, the files are copied as they are. A physical copy, not `pg_dump`, so the
   archive restores on the same image without a separate load step.
5. **Zigbee2MQTT** (`data/z2m`): if it is running it is stopped, `data/z2m` alone is copied, and it
   is started again, also when the copy fails or the run is interrupted (step 2).
6. Which services are running is read with the color profiles and the operator's profiles active,
   as `down` does, so `app-blue`, `app-green`, `timescale` and `zigbee2mqtt` are all seen.

### Restore

1. **Check before changing anything.** The archive is listed twice with GNU tar, under `LC_ALL=C`
   and with `--quoting-style=escape`, which prints every member on one line with any unprintable
   byte escaped: `tar -tzf` for the names and `tar -tvzf` for the type and mode, which are the
   first field of each verbose line, matched to the names by line number. An escape never stands
   for `/` or `.`, so the checks below hold on escaped names. It is refused when:
   - a member is anything but `.env`, `config/sensable.yaml`, `secrets`, `data`, or a path under
     `secrets/` or `data/`;
   - a name holds a `..` component or starts with `/`;
   - a member is anything but a regular file or a directory (type `-` or `d`): symbolic and hard
     links, devices, FIFOs and GNU extension types are refused;
   - a member carries a setuid, setgid or sticky bit;
   - the archive lacks any of `.env`, `config/sensable.yaml`, `secrets/` or `data/`, so a restore
     never leaves the checkout without one of them;
   - the listing fails (not a gzip tar, truncated).

   A refusal names the reason and the first offending member, and changes nothing: no prompt, and
   no `docker` call after the version check every command makes.
2. The existing confirmation prompt, then `down` with the color profiles active, as the `down`
   verb does.
3. The current `.env`, `config/sensable.yaml`, `secrets/` and `data/`, those that exist, are moved
   into `backups/restore-previous-<timestamp>/` (mode `0700`), and its path is printed before the
   first move, so an operator whose restore was cut off by a power loss knows where the previous
   tree is.
4. The archive is extracted under `umask 077` with `--no-same-owner --no-same-permissions
   --no-overwrite-dir`, so every file belongs to the user running the command (then handed to the
   stack's user under sudo, as today) and keeps no group or other permission, setuid, setgid or
   sticky bit from the archive; only the owner's own bits are read from it. Under sudo, `backups/`
   and the moved-aside tree are handed to the stack's user too, so that user's next `backup` can
   write there and can delete the moved-aside tree.
5. `data/pomerium/autocert`, which no backup holds, is moved back from the moved-aside tree unless
   the archive put one in its place, so a restore keeps the host's ACME account and certificates
   as today's restore does. The restore has succeeded by then: if this move fails, the directory
   stays in the moved-aside tree, the command says so and carries on handing the files to the
   stack's user.
6. If step 4 fails, or the run is interrupted (`INT`, `TERM`) after step 3, whatever it wrote
   to those four paths is removed and the moved-aside copies are put back, and the command fails
   naming the archive. If it succeeds, the command prints the moved-aside directory and says to
   delete it once the restored stack is confirmed.

## Threat model

- **What crosses the boundary:** the archive given to `restore`. It is usually the operator's own,
  but it has been stored off the host, possibly copied by hand, and may be mistaken or altered.
  `restore` is written to run under sudo, so whatever it extracts lands as root.
- **Who controls it:** whoever could write to the place the archive was kept.
- **What must be refused:** a member outside `.env`, `config/sensable.yaml`, `secrets/` and
  `data/` and the `secrets` and `data` directories' own entries (it could replace `./sensable`,
  `compose.yaml` or source); a path escaping the checkout; a link, which could point an extracted
  path outside the checkout; a device, FIFO or other special type; a setuid, setgid or sticky bit;
  an archive that would leave one of the four paths missing; an unreadable archive; and an owner or
  group or other permission taken from the archive. Criteria 6 and 10 are these refusals, each
  with a test; the owner half of criterion 10 holds through `fix_owner`'s chown as well as
  `--no-same-owner`, so its test shows the result rather than which of the two produced it.
- **Accepted residual risk:** the allowed paths are themselves configuration. `.env` chooses the
  Compose files (`./sensable` takes them from `.env` only), profiles and images, and
  `config/sensable.yaml` and `data/` feed every service. An archive is therefore exactly as trusted
  as the operator's own `.env`: `restore` keeps it from reaching outside those paths or planting
  owners, modes and links, not from configuring the stack it restores.
- Dependency and secret scanning: the repository has no pull request CI; the local suite, which
  attests every merge, runs gitleaks, `pip-audit`, `npm audit` and grype. Nothing to file.

## In scope

Acceptance criteria. Each has a test; the *round-trip* ones run real Docker (below).

1. **Round trip on SQLite**: with an app color running and holding rows committed to the WAL but
   not yet checkpointed into `sensable.db` (automatic checkpoints off), and Zigbee2MQTT running,
   `backup` writes an archive whose `data/app/` holds `sensable.db` and no `-wal` or `-shm`; after
   `data/` is wiped and `restore` run, that `sensable.db` passes `PRAGMA integrity_check` and holds
   every row committed before the backup began, and `data/z2m` holds the network key.
2. **Round trip on TimescaleDB**: with `timescale` running and holding rows committed after its
   last checkpoint, `backup` writes an archive whose `data/postgres/pgdata` holds a `backup_label`;
   after `data/` is wiped and `restore` run, the server starts on the restored `data/postgres` and
   holds every row committed before the backup began.
3. Zigbee2MQTT is stopped only around the copy of `data/z2m` and is running again when `backup`
   ends, including when the copy fails.
4. With nothing running, `backup` copies the database files as they are.
5. The archive, the staging directory and a newly created `backups/` are never readable by other
   users; a failed backup leaves neither an archive nor a `.partial`, nor the SQLite snapshot in
   `data/app/`; and the staging directory is gone afterwards. A file that changes while it is
   copied (tar's status 1) does not fail the backup; a fatal tar error (status 2) does. A
   successful backup of a running stack writes nothing to standard error.
6. `restore` refuses, changing nothing and making no `docker` call after the version check, an
   archive holding: a member outside the allowed paths (`sensable`, `compose.yaml`,
   `config/other.yaml`, a bare `config` directory entry); a `..` component; an absolute path; a
   symbolic link; a hard link; a character device; a FIFO; a setuid file; a setgid file; a sticky
   directory; no `.env` (or no `config/sensable.yaml`, `secrets/` or `data/`); a file that is not a
   gzip tar; and a truncated archive.
7. A successful `restore` leaves no file in `data/` that the archive does not hold, other than
   `data/pomerium/autocert` carried over from the previous tree, keeps the previous tree in
   `backups/restore-previous-<timestamp>/`, and names it.
8. A `restore` whose extraction fails puts the previous tree back unchanged.
9. `restore` runs `down` with the color profiles active.
10. Run as root, as under sudo, `restore` extracts no mode from the archive: a member stored
    `0777` comes back with no group or other permission bits. It ends up owned by the stack's user
    whatever uid the archive names, which `fix_owner` already ensures, so only the mode half can
    fail without `--no-same-permissions`. `backups/` and the moved-aside tree belong to the stack's
    user. This test runs the command as root inside a container, with the fake `docker` the other
    restore tests use, since a non-root run cannot tell the flags apart.
11. Interrupted by `TERM` (sent to the command's process group, as Ctrl-C or a service manager
    sends it): a `backup` leaves no staging directory, `.partial` or snapshot and has started
    Zigbee2MQTT again; a `restore` during extraction puts the previous tree back.
12. Docs: [hardware-day.md](../hardware-day.md) section 8 says what the archive holds, how much
    room a backup needs, what `restore` refuses and where the previous tree goes, and its cron line
    keeps the command's errors (only its standard output is discarded); the `./sensable` usage
    text; a `CHANGELOG.md` line; the `tests/ci/` row in AGENTS.md's Layout table, which today
    names fakes and `docker compose config` as the only Docker the tests there use; and #245 and
    #246 ticked in `docs/release-readiness.md`.

The round-trip tests live in `tests/ci/`, which the local suite runs. They run `./sensable`
against real Docker on a small Compose file whose services carry the real ones' names, profiles,
mount points, `user`, `read_only` and `tmpfs`: the app colors and Zigbee2MQTT are stood in by
the app image's Python base, and `timescale` is the image `compose.yaml` ships. Each
test uses its own Compose project name and publishes no host port, so it shares nothing with the
suite's other parallel steps. A companion test reads the real `compose.yaml` and asserts what the
stand-in copies (those mounts, `PGDATA`, `user`, `read_only`, `tmpfs`), so the two cannot drift
apart unnoticed. What the stand-ins cannot prove: that the app image itself has `python` on its
path (it inherits it from the same base), and how the real Zigbee2MQTT behaves when stopped.

## Out of scope

- Encrypting the archive, or moving it off the host: the operator's tool does that
  (hardware-day.md).
- A backup taken during a `cutover` (`active_color` neutral): nothing here changes the cutover.
- Backing up as part of `cutover`: [cutover-backup.md](cutover-backup.md) runs this backup there
  (#233).
- Keeping `backups/` out of the Docker build context (#253). Until it lands, a `./sensable build`
  sends `backups/`, staging directories included, to the Docker daemon, as it does today.
- Restoring across a TimescaleDB major-version change: a physical copy restores on the image that
  made it.
- Pruning old archives or old `restore-previous-*` directories.
- Who owns an archive written under sudo (root, as today).
- Cleaning up after a power loss mid-backup: a `backups/.staging-*` directory or `.partial` may be
  left for the operator to delete, and Zigbee2MQTT stays stopped until the next `up`.

## Deferred

(none yet)

## Assumptions

- The online SQLite copy runs in the running app color's own image (`python` is on its path), so
  the host needs no SQLite or Python.
- `pg_basebackup` connects over the container's local socket as the configured role, which the
  image's `pg_hba.conf` trusts for replication (checked against
  `timescale/timescaledb:2.32.1-pg17`, whose initialization writes it; an operator who edited
  `data/postgres/pgdata/pg_hba.conf` would see the backup fail, not a wrong copy).
- The host's `tar` is GNU tar. The README asks for a Linux host; the Debian-family systems that
  covers, Raspberry Pi OS included, ship it.
- Archives made before this change hold the same member paths, so `restore` accepts them.
- `backups/` sits on the same file system as `data/`, so the move-aside is a rename; where it does
  not, the move is a copy, slower but still correct.
- Every service in `compose.yaml` runs as the stack's user, so `0700`/`0600` files after a restore
  are readable by everything that reads them.
