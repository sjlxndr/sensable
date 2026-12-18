<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: blue/green standup, switch cleanly without losing the session

Status: implemented (PR #223)

Amended by [lan-only-stack.md](lan-only-stack.md): under lan-only, setup now renders a Pomerium
config with public routes to the ingress, and refuses lan-only unless TLS is `local` and both bind
addresses are loopback or private.

Amended by [renderer-follows-setup.md](renderer-follows-setup.md): `setup` brings `pomerium-render`
onto the image it ran, so a release that changes `config_text` changes Pomerium's config at `setup`
or `up`, never at a switch.

Amended by [cutover-backup.md](cutover-backup.md): `cutover` runs `./sensable backup` before the
quiesce when the target will migrate, so the Deferred pre-migration backup is taken.

## Requirement

The owner, 2026-12-09: "build a blue/green standup process so that I switch cleanly between old
and new containers and don't lose my session. will need coordination with the web service and/or
pomerium", amended the same session: "We might not need to mess with pomerium if we put an nginx
container we control in front."

Deploy a new app image beside the running one, confirm it comes up fully before any traffic moves
to it, switch to it without logging the operator out, and retire the old one, with at most one
container writing the database or the broker at any instant, and never two. A brief read and write
interruption during the switch is accepted (Decision B below); the session is never interrupted.

## Audience

Whoever implements or reviews this change, and later whoever operates an upgrade, writes a database
migration, or changes the stack's front edge. It says what `parked` and `active` mean for an app
container, how at most one container writes at a time across a handoff, how traffic moves between
colors, what a release's migration may and may not do, and which `./sensable` commands drive the
sequence. It assumes [config-reload.md](config-reload.md) (how a changed file reaches a running
container), [ADR-0005](../adr/0005-auth-pomerium-pluggable-idp.md) (the app verifies identity, it
holds no session), [ADR-0025](../adr/0025-pomerium-config-rendered-by-its-own-container.md) and
[ADR-0032](../adr/0032-blue-green-app-behind-a-controlled-ingress.md).

## Two decisions this spec is built on

* **Decision A** (owner, 2026-12-09): blue/green supports releases that carry a migration, under the
  expand-contract discipline in [Migrations and rollback](#migrations-and-rollback).
* **Decision B** (owner, 2026-12-09): the switch is a **brief-pause** cutover, not a zero-downtime
  one. The old color stands fully down (to `parked`) before the new one promotes, so there is a
  window, lasting the old color's teardown plus the new color's migration and startup, in which the
  ingress has no active upstream and reads as well as writes return `503`. On a single-instance
  deployment this is worth far less machinery than keeping reads live across the switch. The session
  is held by Pomerium, not the app, so it survives the pause untouched. An earlier draft kept a
  `demoted` state that served stale reads across an overlapping handoff; a gate review
  (PR #223) showed that overlap could not hold the single-writer invariant, and this decision
  replaces it.
* **Decision C** (owner, 2026-12-09): a `cutover` back to the old color is a real, data-preserving
  rollback even after the new color ran a migration, by [skip-upgrade-when-ahead](#migrations-and-rollback):
  promotion upgrades only when the database is behind the image, and leaves a database that is ahead
  of the image as it is.

## Why the session is not at risk, and what is

The app holds no session. It runs no login flow: every request carries `X-Pomerium-Jwt-Assertion`,
which `JwtHeaderVerifier` (`app/src/sensable/auth/__init__.py`) checks against the issuer's JWKS.
The session lives in Pomerium (the `_sensable` cookie set in `config_text`,
`app/src/sensable/pomerium.py`). So swapping the app container cannot log the operator out, as long
as Pomerium itself is not swapped and its config is not rewritten out from under it. After the
one-time first rollout below, no switch restarts Pomerium or rewrites its config.

What is at risk is the data, because an app container is not only a web server. It runs the MQTT
ingest and four background writers, all started in the lifespan of `create_app`
(`app/src/sensable/api/app.py`): `s.transports.tasks()` (ingest), `alerts.run`, `_maintenance`
(rollup and prune), `remote.run` and `automations.run`. `build_services` in that file is itself not
read-only: `alerts.rescope()` writes `alert_state` and can fire offline-alert pushes, `users.start()`
rewrites `data/app/users` (the file `pomerium-render` watches), and `automations.tick()` writes a
pause row. And `Storage.open` (`app/src/sensable/storage/repo.py`) runs the migration on every start.
Even a read looks like a write: every authenticated request passes through `principal`
(`app/src/sensable/api/deps.py`), which calls `storage.ensure_user` and updates `last_seen_at`. Three
facts force a single writer and shape the standup:

* **One MQTT identity.** Each connection uses `identifier=f"sensable-{self.kind}"`
  (`app/src/sensable/connections.py`), fixed, not per container. Two ingesting containers connect
  with the same client id, so the broker evicts one when the other connects; both reconnecting, they
  flap.
* **One SQLite writer.** This deployment stores to SQLite (`database_url` default
  `sqlite+aiosqlite:////data/sensable.db`; no `timescale` profile). Both colors mount the same
  `./data/app`. WAL (set on every connect) lets many readers run while one writer writes, but there
  is still exactly one writer, and readings roll up into `readings_hourly` (keyed by
  `device_id, property, bucket`), which a second ingester would double.
* **A full start writes and migrates.** Because `build_services` and `Storage.open` write and migrate,
  a second container must not do a full start while the first is live. This is why the idle color is
  *parked* rather than fully initialized (below), and why the old color is quiesced to *parked* before
  the new one promotes.

## <a id="states"></a>The two container states

Role is derived, not stored on the container: a container is **active** when its immutable
`SENSABLE_COLOR` equals `data/deploy/active_color`, and otherwise it is **parked**. Those are the two
settled roles. A promotion and a demotion each take time (a migration, a drain), and while one is in
flight the container reports neither settled role on `/readyz` but a transitional `starting` or
`stopping`, so `./sensable`'s confirm-waits can never read a half-finished transition as a finished
one. This matters most on an abort: a target that is still migrating must not report `parked`, or the
CLI would re-promote the old color while the target's migration is still running, and two migrations
would race on one database.

* **parked**. The lifespan builds **no** services, opens no storage, runs no migration, connects no
  MQTT, starts no writers. It answers `/healthz` (the process is up and the image is valid) and
  `/readyz` (reporting `role: parked`, not ready), and answers every other route `503` with a
  `Retry-After`. That refusal is checked **before** the CSRF check in `SecurityMiddleware`, so a
  parked container cannot write by any path, `ensure_user` included. The role watcher runs. This is
  the quiet state that makes a standup and the cutover pause safe: a parked container touches neither
  the database, the users file, nor the broker.
* **active**. The lifespan (or a promotion) builds services, migrates the database *if it is behind*
  ([Migrations and rollback](#migrations-and-rollback)), starts ingest and the four writers, and
  serves the whole API.

A container writes the database or holds the MQTT identity only while **active**, with two bounded
exceptions during a transition: while `starting`, opening storage and the migration (the open's own
`PRAGMA journal_mode=WAL` and the migration's DDL), and while `stopping`, the in-flight drain's
`last_seen_at`. Neither overlaps the other color, because the cutover confirms the old
color settled `parked` before the target starts migrating, and `starting`, `stopping` and `parked`
containers alike refuse every non-health route (checked before the CSRF check in `SecurityMiddleware`),
so no new request reaches a writer except on an `active` container. That is the single-writer
guarantee, enforced by construction rather than by a write-refusing middleware layered over a
still-built container. Every promotion builds services afresh and reloads site config, so a
long-parked color promotes on current data rather than stale memory. Demotion tears the services down
**in order**: it first flips the role so new non-health requests `503`, then ends any held
`/api/v1/events` stream itself (the `events` handler in `app/src/sensable/api/routes.py` otherwise
loops until the client disconnects, up to an hour, so a demotion that waited for it would never
settle). It ends them by **closing the bus**, which the `events` loop both re-checks and **waits on**: rather
than waiting on its subscriber queue alone (up to the 15 s keepalive, so a close checked only each
iteration would be noticed up to 15 s late, half the quiesce budget), the loop waits on the queue and
`Bus.wait_closed()` together (`asyncio.wait(..., timeout=15)`), so closing the bus returns the wait at
once and the stream ends. Because closing the bus, not a snapshot of the streams held at that instant,
is what ends them, a stream a request opens just after the flip (one already past the role check) sees
the bus already closed and ends too, so it cannot hold the drain open.
Then it stops the
workers and closes MQTT, lets the remaining in-flight requests drain (an in-flight `principal` call,
`app/src/sensable/api/deps.py`, reaches `ensure_user`, which writes `last_seen_at`), and closes
storage last, leaving the container `parked` and present for a later promotion, which is what a
`cutover` back uses as a rollback. Because storage closes only after the drain, no write lands after
the container reports settled `parked`.

The workers stop and MQTT is released **before** the drain, not after, so a demotion that cannot
finish the drain still leaves no writer but the one in-flight request. The drain itself is bounded by
`SENSABLE_DRAIN_GRACE_SECONDS` (`drain_grace_seconds`, default 10 s, shorter than the quiesce timeout below).
If a request does not finish within it, the demotion does **not** close storage and does **not**
report `parked`: a request still holding a database connection could write after storage was reported
closed, and a reported `parked` would let the cutover promote the target while this request might
still write, which is two writers. It retains the services and holds in `stopping` instead. While a
teardown is held this way the watcher **refuses to promote the same color back to active** (that would
open a second storage and run a second set of writers in one container), so the only resolution is the
cutover's quiesce timeout hard-stopping the container, which ends the stuck request with the process.
The single-writer guarantee therefore never rests on the drain finishing in time; it rests on `parked`
being reported only after storage is closed, and on no promotion running over a held teardown.

There is deliberately no third "serve stale reads while handing off" state. Reads are not kept live
across the switch (Decision B); the container is either serving everything (active) or serving only
health (parked).

`readyz` reports the container's actual phase, not the role the file asks for: `active` only once the
build, migration and worker start have completed; `parked` only once storage is closed (for a
demotion, after the drain above; for a promotion stood down by the cancel check, after its storage is
closed again); and `starting` or `stopping` while a promotion or demotion is still running.
`./sensable` waits on the two settled reports only, so it never treats a half-finished transition as
done; in particular a target mid-migration reports `starting`, never `parked`, so an abort cannot
re-promote the old color until the target has actually stood down and closed storage. A settled
`parked` report means no further write can land. To close the sub-poll window where a container still
reports its previous settled role before it has observed a new `active_color`, `/readyz` also echoes
the `active_color` value the watcher has **observed**. The watcher updates that echo on every
reconcile, a no-op read included (so a parked container that reads the neutral value and stays parked
still updates its echo to neutral), and updates it **atomically with any phase change the read
triggers**, so there is never a moment when the container has read a new value but still echoes the
old one. `./sensable` waits for a settled report whose echo equals the value it just wrote: a target
that has not yet observed a neutral write still echoes the target color and is never mistaken for one
that stood down in response to it. The neutral value `./sensable` writes is the literal `none` (an
unrecognized string, so still neutral per [the watched file](#active-color)), chosen over an empty
string so the echo is unambiguous. A container is ready only when settled `active`; `active` keeps
readiness's current meaning (database, and MQTT connected).

## <a id="active-color"></a>Role from one watched file

`data/deploy/active_color` holds `blue`, `green`, or a **neutral** value (empty, absent, or any
unrecognized string, which all mean "no color is active"). Each container reads it at start and
watches it (polling, as `pomerium-render` polls), and moves itself between `parked` and `active` when
it changes, without a restart. The file is mounted **read-only** into the app containers and written
only by `./sensable` on the host (atomically, by rename); `./data/deploy` is mounted as a directory,
read-only, not a single file, so the renamed file's new inode is visible to the watcher, the lesson
`config-reload.md` records for Pomerium. A neutral value leaves **every** container parked: the safe
state, and the one the cutover drives through deliberately. A transient error reading the file (an
`OSError` other than "not found") leaves the container in its current state rather than demoting it,
so a flaky read does not stand an active color down. `sensable setup` creates the file (default
`blue`) if absent, and `./sensable` never lets it and the ingress upstream disagree (below).

## The switch runs through a controlled ingress, not Pomerium

A new `ingress` service (nginx we configure) sits between Pomerium and the app on the `edge` network.
Pomerium's routes target `http://ingress:8000` once (set in `config_text`); after the first rollout no
switch changes Pomerium. The ingress proxies to the active color; a switch rewrites its upstream and
reloads it (`nginx -s reload`, a graceful drain). The auth layer is untouched per switch. Details of
the ingress container are in [The ingress](#ingress).

### <a id="handoff"></a>The cutover quiesces, promotes, then switches

`blue` and `green` are separate processes in separate containers. Their only shared signal is
`active_color`, and each has only its own view of it; an in-process lock cannot coordinate the two.
So the handoff is serialized by `./sensable` on the host, which writes the file and **waits for a
confirmed state** (per [the settled-role rule](#states)) before the next write, rather than writing
once and letting both colors race off the same value. A single write that named the target directly
would tell the old color to stand down and the new color to come up at the same instant, with nothing
proving the old one stopped writing before the new one started. The neutral phase is what removes that
race:

1. **Quiesce.** Write `active_color` to the neutral value. The old (active) color's watcher refuses
   new requests, stops its writers and closes MQTT, lets in-flight ones drain, closes storage, and goes
   `parked`; the idle color stays `parked`. `./sensable` waits (under the quiesce timeout below) until
   the old color reports settled `parked`. **No container is active, so none writes**, and this is
   proven before the next step rather than hoped.
2. **Promote the target.** Write `active_color` to the target. The target (parked) opens storage and
   migrates the database if it is behind, re-reads `active_color` (the cancel check, below),
   and only then runs the side-effecting build steps and starts ingest and the writers. `./sensable`
   waits until it reports settled `active` and ready. The old color stays `parked` (the file names the
   target, not it). Because step 1 was confirmed, the target is the sole writer from the moment it
   opens storage.
3. **Switch traffic.** Rewrite the ingress upstream to the target and `nginx -s reload`. Reads and
   writes resume against the target. Any `/api/v1/events` stream the browser held was already ended by
   the old color when it demoted in step 1, so the browser's reconnect loop has been retrying across
   the pause; the reload repoints nginx so the next retry lands on the target (criterion 7).
   `worker_shutdown_timeout` is only a backstop, for a connection the app did not close itself.

The ingress points at the old color until step 3, and the old color is `parked` from step 1, so from
step 1 until step 3 the ingress has no active upstream and every non-health request returns `503`
(reads included). That is the brief pause of Decision B: its length is the old color's teardown plus
the target's migration and startup. The session is untouched throughout (it lives in Pomerium), and
writes that `503` are retried by the caller.

**The cancel check and in-process serialization.** Within one container a promotion
and a demotion are serialized by a single lock the role watcher holds, so they never interleave;
across the two containers the only serialization is `./sensable`'s confirm-waits (step 1). `build_services`
is factored into three parts in this order: first `Storage.open` and the migration, whose only writes
are the migration itself and the WAL pragma; then the **cancel check**, a re-read of `active_color`;
then every other build step and the writers and the MQTT identity. Several of those later steps write
application data before `users.start` ever runs, `site_settings.start` (`save_site_settings`),
`device_settings_admin.start` (`_copy_labels`) and `remote.start` (`_save`) among them, which is why
the check sits immediately after the migration and ahead of all of them, not merely ahead of
`users.start`. If the re-read no longer names this color, or cannot be read, the promotion closes
storage and stays `parked`, having run at most the migration. So an aborted target never writes
application data, rewrites the users file, rescopes alerts, sends a push, ingests, or takes the broker
identity. Completing the migration is safe: the old color is parked for the whole promotion, so the
migration runs with no second writer, and on a cutover back the old image skips the now-ahead upgrade.
A flip noticed only after the writers have already started is handled by the next reconcile demoting
the container; because the old color is parked for that whole window, the brief start-then-stop is
never a second concurrent writer.

**Abort.** The promote and switch phases share a timeout (`SENSABLE_CUTOVER_TIMEOUT`, default 300 s,
enough for a migration), and the quiesce phase has its own (`SENSABLE_QUIESCE_TIMEOUT`, default 30 s,
enough for a teardown); a color that never reports settled `parked` within its quiesce timeout is
stopped with `docker compose stop app-<color>` as the hard confirm. A hard stop is safe mid-migration
because the migration is transactional on its connection
([Migrations and rollback](#migrations-and-rollback)): a killed migration rolls back to the last
stamped revision and the re-promote re-runs it (the classifier reads it `behind`, not `ahead`). If the
target fails to reach settled `active` and ready, or the ingress reload
fails, `./sensable` aborts **through the same quiesce, symmetrically**: it writes the neutral value,
waits for the target to confirm settled `parked` (stopping `app-<target>` if it will not settle), and
only then brings the old color back, with `docker compose start app-<old>` first if the quiesce had
hard-stopped it, writes the old color to `active_color`, and waits for it to resettle `active`. A target
the quiesce hard-stopped stays stopped until a later `cutover <target>`, which `docker compose start`s
it first, symmetric with the old-color restart here. The old
color re-promotes against a database the target may already have migrated ahead of the old image;
[skip-upgrade-when-ahead](#migrations-and-rollback) lets it start instead of crashing. If the abort was
triggered by a failed ingress reload, `./sensable` first restores the ingress upstream file to the old
color, so the file and the running config agree; the ingress is left on the old color. If the old color
still fails to resettle `active`, `./sensable` leaves `active_color` naming the old color (so a later
`up` brings it back), stops, and reports rather than leaving a half state; recovery is a manual
`up`/`cutover`.

### The commands

`./sensable standup [color]`: build or pull the `.env` image, create the idle color beside the active
one with `docker compose up -d --no-deps app-<color>` (only that service, so Pomerium, the renderer
and the ingress are untouched). It comes up `parked`, because `active_color` still names the other
color, so it neither migrates nor writes. It runs the image pinned to that color's own version
variable (below), so standing up a new tag for one color never moves the other. `standup` refuses the
color that is already active, since there is no idle color to stand up. It verifies the container
answers `/healthz` (the container runs on the new image) and, with a CLI probe that opens the database
**read-only** (the parked process itself opens no storage) and classifies it with the same one
classifier the [migration step](#migrations-and-rollback) uses, reports whether a cutover will migrate:
`pending` when the database is behind the image, `current` when it is at the image's head, and `ahead`
when the database carries a revision this image does not know (a newer image ran it; a cutover would
skip the upgrade). The new image is fully exercised, build, migration and all, at promotion in the next
step, before any traffic moves to it.

`./sensable cutover [color]`: the three steps of [the handoff](#handoff), with the abort path.

`./sensable retire [color]`: stop and remove the now-parked old color. Until then, `cutover` back to
it is the rollback, within the limits in [Migrations and rollback](#migrations-and-rollback).

`./sensable up` brings up the active color named by `active_color` (default `blue`), the ingress, and
the rest of the stack, not both colors. It runs setup first; setup and `up` derive the ingress
upstream from `active_color` and never reset it to a fixed color, so a plain `up` cannot disagree with
`active_color`. If `active_color` is neutral (an interrupted cutover left it so), `up` recovers the
color from the ingress upstream file, which an interrupted cutover still has naming the previous active
color because the ingress switch is the last step, and writes that color back to `active_color`
(falling back to the default `blue` only if the ingress file names nothing usable). So the file always
names a concrete color after an `up`, the container does not stay parked forever, and recovery lands on
the color that held the data rather than guessing. `./sensable down`, `status` and `logs` see both
colors. `./sensable status` shows each color's
presence, state, image version, the `active_color`, and the color the ingress points at, and warns if
the ingress upstream and `active_color` disagree.

### The first rollout is a one-time step

Moving an existing deployment onto this feature changes Pomerium's app routes from `http://app:8000`
to `http://ingress:8000` once, a single Pomerium config rewrite and a brief blip, done by `./sensable
up` on the upgraded stack, which also stops and removes the old single `app` container: it is an
orphan under the new names, and left running it would ingest as a second writer. So on the first
rollout `up` stops and removes the old `app` container **before** it starts `app-blue` (an explicit
stop, not relying on `--remove-orphans`' timing, which does not guarantee the orphan is gone before
the new container starts), so the two never ingest at once; it still passes `--remove-orphans` to
clear the orphan from Compose's state. After it, `config_text`'s app target is the constant ingress host, so a
later version bump does not rewrite Pomerium (the indirection is what removes per-deploy Pomerium
churn). `pomerium-render` runs the app image; because its rendered output no longer varies with the
app version, recreating it on a new image does not change Pomerium's config.

## <a id="migrations-and-rollback"></a>Migrations and rollback

* **Migration runs at promotion, on the active container only.** A `parked` container does not
  migrate, so a `standup` never touches the shared schema. At promotion the target is the sole writer
  (the old color is parked, confirmed in the quiesce phase), so its migration runs without a second
  writer present.
* **A hard-stopped migration rolls back cleanly, so an abort cannot corrupt the schema.** A migration
  must be transactional, so that a kill rolls the schema back to its last stamped revision rather than
  leaving it half applied. Backends differ on whether that comes for free: Postgres and TimescaleDB
  have transactional DDL natively, while SQLite does not, because the pysqlite driver autocommits each
  DDL statement (confirmed by probe, PR #223: two `CREATE TABLE`s run before any DML survive an aborted
  `engine.begin()` on `sqlite+aiosqlite`). Rather than branch on the driver name inside the migration
  env, the **storage backend** declares how it makes a migration connection transactional for DDL: a
  per-backend hook the migration step calls, which applies the explicit-`BEGIN` recipe for SQLite and
  is a no-op where DDL is already transactional. The indirection is the point: a future backend adapts
  by implementing that hook, not by editing the env, so no migration-crash-safety logic sniffs the
  dialect inline and nothing here is SQLite-specific beyond SQLite's own implementation of the hook.
  With it in place, when the abort's quiesce hard-stops a target still migrating
  ([the handoff](#handoff)), the database rolls back to its last stamped revision, the classifier reads
  it `behind`, and the re-promoted old color re-runs the migration from a clean schema rather than
  failing on a half-applied one. The hook lives on the storage open path, which already branches on
  `engine.dialect.name` (`Storage.open`, `app/src/sensable/storage/repo.py`), and it wraps the
  `migrate.upgrade` call rather than sitting inside Alembic's env. This covers an exception raised
  during the migration; a process `SIGKILL` mid-migration relies instead on the database's own journal
  recovery on the next open (SQLite's WAL/rollback journal), which is the engine's job, not this spec's,
  and is not separately tested. A pre-migration backup as a second safety net is taken by `cutover`
  when the target will migrate ([cutover-backup.md](cutover-backup.md)).
* **Promotion upgrades only when the database is behind the image (skip-upgrade-when-ahead).** One
  classifier resolves the database's current Alembic revision against the image's own migration scripts
  into four cases, and both the migration step and `standup`'s read-only probe use it: **fresh** (no
  revision stamped) and **behind** (a revision the scripts know that is not head) both upgrade to head;
  **at head** is a no-op; **ahead** (a revision the scripts cannot resolve, so a newer image ran a
  migration this image does not carry) runs no upgrade and leaves the schema as it is. Alembic's own
  `command.upgrade` to head raises `Can't locate revision` against an ahead database rather than
  treating it as a no-op (confirmed by probe, PR #223), so the skip is a deliberate check before that
  call, not a property of Alembic. The classifier also replaces today's `pending()`
  (`app/src/sensable/storage/migrate.py`), which returns `current != head` and so wrongly calls an
  ahead database "pending".
* **Migrations are expand-contract (backward-compatible).** A release's migration only adds: new
  tables, nullable or defaulted columns (the default **server-side**, since the old code's ORM defaults
  do not apply to rows it does not know it is writing), new indexes. This is what makes
  skip-upgrade-when-ahead a *correct* rollback for schema: a `cutover` back to the old image leaves the
  newer schema in place and runs the old code against it, and the old code works because the added
  shapes are ones it simply does not use. What expand-contract does **not** cover is new *data values*
  the new code writes into existing columns, a new enum member, a new panel kind, that the old code
  rejects on read; a release that introduces those is breaking for rollback purposes and is treated as
  forward-only (below) even when its schema change is additive. Destructive or renaming ("contract")
  steps likewise wait for a later release, after the color that needed the old shape is retired. This
  discipline is recorded here, in ADR-0032, and in AGENTS.md.
* **The new code never reads a schema older than its own.** Because the parked color does not serve app
  reads and migrates (when behind) before it serves anything at promotion, the new image never queries
  a schema older than its own.
* **A genuinely breaking release is forward-only.** When a release cannot keep the old color working
  against the new schema, it is not a blue/green deploy: the operator takes a backup
  (`./sensable backup`) and recreates in place (the current `./sensable up` path, a brief downtime),
  and `cutover` back is not offered.

## <a id="ingress"></a>The ingress

* **Image:** a pinned `nginxinc/nginx-unprivileged` tag, which is built to run non-root and read-only;
  it takes the `x-hardening` anchor (`read_only`, `cap_drop: [ALL]`, `no-new-privileges`, non-root
  `user`). Its pid, temp and cache paths sit on a `tmpfs` at `/tmp`. The stock `nginx` image is not
  used because its entrypoint writes under `/etc/nginx` at start, which `read_only` forbids.
* **Its own `nginx.conf`.** `pid` and `worker_shutdown_timeout` are main-context directives, so they
  cannot live in an `http`-level `conf.d` snippet. The ingress has a full `nginx.conf` (main + `events`
  + `http` + `server`) generated by setup, mounted from the directory `./data/ingress` (read-only in
  the container; a directory, not a single file, so an atomic rename gives a new inode the container
  sees, the lesson `config-reload.md` records for Pomerium). nginx runs with `-c` pointing at it, and
  the reload uses the same `-c`.
* **Reload:** `./sensable` issues `docker compose exec ingress nginx -c <conf> -s reload` as the
  container's own uid (equivalently `docker kill -s HUP`). The app ends held `/api/v1/events` streams
  itself when a color demotes (step 1), so by the reload the browser is already reconnecting;
  `worker_shutdown_timeout 30s` is a backstop that closes any connection the app did not close, within
  30 s, rather than letting it keep the old worker alive indefinitely. The app's own reconnect loop,
  not nginx, is what reopens the stream against the new color (criterion 7).
* **Upstream re-resolution:** nginx resolves `proxy_pass` names at load, so the config names the active
  color through a variable with Docker's embedded resolver (`resolver 127.0.0.11 valid=10s;`, then
  `set $upstream app-<color>:8000; proxy_pass http://$upstream;`, with no URI part so the request path
  passes through). That re-resolves when the active color's container is recreated and lets the ingress
  start before the color is in DNS instead of exiting with "host not found".
* **SSE and bodies:** for `/api/v1/events`, `proxy_buffering off`, `proxy_read_timeout 1h` (well over
  the app's 15 s keepalive), `proxy_http_version 1.1`, `proxy_set_header Connection "";`.
  `client_max_body_size 25m;` (nginx defaults to 1 MB, while Pomerium/Envoy imposes no cap today; 25m
  is comfortably above any body the app accepts and is revisited if a larger upload lands).
* **Identity header:** the ingress passes `X-Pomerium-Jwt-Assertion` through unchanged and adds no
  `X-Forwarded-*` or `real_ip` trust. The app verifies the JWT signature regardless, so a
  client-forged header fails as it does today.
* The ingress publishes no host port; it is reached only from inside the `edge` network, exactly as
  `app:8000` is today.

## <a id="callers"></a>Compose changes and the callers of the `app` service

Renaming the `app` service to `app-blue` and `app-green` (one anchor, profiles `blue` and `green`)
touches every caller of the name. Searched from the repo root; each is updated by this change:

* `compose.yaml`: `pomerium` `depends_on: app` becomes `depends_on: ingress`; `pomerium-render` drops
  its `depends_on: app` (it polls and tolerates an absent `users.json`). A new hardened `ingress`
  service is added on `edge`. Each color's image is pinned by its own version variable
  (`SENSABLE_VERSION_BLUE`/`SENSABLE_VERSION_GREEN`, each defaulting to `SENSABLE_VERSION`), so a
  standup that bumps one color's tag does not move the other. The two variables are documented in
  `config/sensable.example.yaml`'s companion `.env` guidance and the README.
* `sensable`: `cmd_setup`'s `dc build app`; `up`, `down`, `status`, `logs`, `restart` and the
  `usage()` text learn the colors (profiles below).
* `Makefile`: `docker compose build app simulator`.
* `.github/local-suite`: `images()` runs `docker compose build app simulator`.
* `tests/e2e/run.sh` and `tests/e2e/proxy.sh`: `app` in their `build`, `up -d --wait`, `ps`, `stop`
  lines becomes the default active color (`app-blue`); `tests/ci/test_e2e_builds.py` (the expected
  image sets `{"app","simulator","browser"}` and `{"app","simulator"}`) updates with them.
* `README.md` (the `./sensable logs [service]` example lists `app`), `AGENTS.md` and other docs naming
  the `app` service, plus `.github/ISSUE_TEMPLATE/bug.yml` (`./sensable logs app`) and
  `config-reload.md` (`restart app`), are updated narratively.

Profiles: `./sensable` passes the needed color profile alongside the operator's own `COMPOSE_PROFILES`
from `.env` (Compose unions them), so `blue`/`green` never clobber `zigbee`, `dev` or `timescale`.
`up` enables the active color; `standup` the idle one too; `status`, `down` and `logs` enable both.

## In scope

1. `SENSABLE_COLOR` per app container; `data/deploy/active_color`, created by `sensable setup`
   (default `blue`), mounted **read-only** in the app, written only by `./sensable` (atomic rename);
   role derived from them, with a neutral/missing/invalid value leaving a container `parked`, and a
   transient read error leaving it where it is.
2. The two states ([parked/active](#states)) and a runtime role watcher that moves between them
   without a restart: promote (open storage, migrate if behind, the cancel check in
   [the handoff](#handoff), then the side-effecting build and ingest and the four writers) and demote
   (refuse new requests, end any held SSE stream, stop the workers, close MQTT, drain the rest, close
   storage, go parked). Promote and demote in one container are serialized by a single lock the watcher
   holds, so they never interleave; the cancel check in [the handoff](#handoff) closes the window where
   an aborted promotion could become a writer. The lifespan is factored so its active-start and its
   stop are the same `start_active`/`stop_active` the watcher uses; a parked start builds nothing.
3. A container that is not settled `active` (`parked`, `starting` or `stopping`) `503`s every
   non-health route (`GET` and `UNSAFE` alike), ahead of the CSRF check, so a request reaches
   `ensure_user` or any writer only on an `active` container; the migration (while `starting`) and the
   in-flight drain's `last_seen_at` (while `stopping`) are the only writes outside `active`. `readyz`
   gains a non-active branch (it reads no `svc`), reports the container's phase (settled
   `active`/`parked`, or transitional `starting`/`stopping` while a promotion or demotion runs so a
   mid-transition is never read as settled) and echoes the `active_color` it last acted on, is never
   ready unless settled `active`, and keeps its database+MQTT meaning for active.
4. `compose.yaml`: `app-blue`/`app-green` from one anchor (profiles `blue`/`green`); a hardened
   `ingress` nginx on `edge` with no host port; the caller updates in [Callers](#callers).
5. `pomerium.py`: the app routes target `http://ingress:8000`.
6. The ingress `nginx.conf` in `data/ingress`, generated by setup, meeting [The ingress](#ingress):
   own full config, variable upstream + resolver, SSE settings, `worker_shutdown_timeout`, tmpfs
   pid/temp, identity header passed through, `client_max_body_size 25m`.
7. `./sensable` verbs `standup`, `cutover` (quiesce/promote/switch + abort), `retire`, `status`; `up`
   starts one color and never resets the ingress upstream away from `active_color`; a small `sensable`
   readiness/role probe `./sensable` polls via `docker compose exec`.
8. Migration at promotion on the active only, skip-upgrade-when-ahead, the expand-contract rule, and a
   backend-provided transactional-DDL hook so a hard-stopped migration rolls back to its last stamped
   revision (the indirection keeps it adaptable per backend, not SQLite-specific inline), documented in
   the spec, ADR-0032 and AGENTS.md.
9. **Folds #150**: `cmd_setup`, `cmd_check` and `cmd_pair` read `SENSABLE_IMAGE`, `SENSABLE_VERSION`
   and `SENSABLE_MQTT_BASE_TOPIC` from `.env`/`data/app.env`, not the invoking shell.

### Acceptance criteria

Each names a test shape.

1. **Role from file.** Unit: `SENSABLE_COLOR` equal to `active_color` resolves active; differing,
   neutral, missing, empty or `"purple"` resolves parked. (test the resolver directly.)
2. **Parked writes and migrates nothing.** Integration: start a container whose color is not the
   `active_color` with a storage double that records calls; the migration is not run, no row is
   written, `data/app/users` is unchanged, `transports.connected` is False, `/healthz` is 200,
   `/readyz` reports `parked` and not-ready, and `GET`/`POST /api/...` both return `503` (so
   `ensure_user` never runs).
3. **Promotion builds, migrates, starts; rebuilds fresh; and is cancellable.** Integration: flip
   `active_color` to a parked container's color; within a poll it migrates, builds,
   `transports.connected` becomes True, the writers run, `/readyz` reports settled `active`, and its
   registry reflects a device row written to the database after it started (proving a fresh build). A
   previously parked container re-promoted also rebuilds fresh. And the cancel check: using a storage
   double that flips `active_color` to the neutral value from inside the migration step (the seam), the
   promotion ends `parked` with `transports.connected` False, no writer running, and **zero storage
   writes after the migration** (asserted on the double, which covers `site_settings.start`,
   `device_settings_admin.start` and `remote.start`, not only `users.start` and the push), proving the
   check sits immediately after the migration and ahead of every build step (a test that moves the
   check after any build step, or removes it, sees a write or the writers start).
4. **Demotion to parked, no writer left, SSE ended, in-flight drained.** Integration: flip
   `active_color` to neutral on an active container; the writers stop, MQTT disconnects, a held
   `/api/v1/events` stream is ended by the demotion (not waited on), storage closes, `GET` and
   `POST /api/...` both return `503`, and `/readyz` reports settled `parked` **without waiting out the
   quiesce timeout** (a test that holds a stream open and asserts the demotion settles well under the
   15 s keepalive timeout, proving closing the bus wakes the stream's wait rather than
   being noticed only on the next keepalive; one that waits for the stream to drain would hard-stop). A
   non-stream request held in flight across
   the flip (one that already passed the role check) completes against open storage before it closes,
   and once `/readyz` reports `parked` no further `ensure_user`/`last_seen_at` write lands. A separate
   unit holds a counted request past `drain_grace_seconds` and asserts the demotion stays `stopping`
   with storage still open rather than reporting `parked`, so a stuck request never lets the cutover
   create a second writer (the quiesce timeout hard-stops it instead).
5. **One writer across the handoff (orchestration).** Unit on `cutover` with `docker compose` fakes,
   asserting the write-and-wait order: writes the neutral value, waits for the old color to report
   settled `parked`, only then writes the target, waits for settled `active`+ready, only then reloads
   the ingress. Reordering (writing the target before the old color is confirmed parked) fails the
   test. Abort cases, each asserting the same quiesce order: (a) the target never settles `active`
   within the phase timeout, so `cutover` writes the neutral value, waits for the target to confirm
   settled `parked` (or stops it), then writes the old color and waits for it to resettle `active`,
   leaving the ingress on the old color; a test where the old color is re-promoted before the target is
   confirmed parked fails, and a target still mid-migration must report `starting` (not `parked`) so the
   wait does not pass early (a fake whose mid-migration probe returns `parked` is caught). The echo is
   asserted too: a fake that reports settled `parked` with a stale echo (the target color, not the
   `none` the CLI just wrote) is **not** accepted, so the echo closes the sub-poll window the `starting`
   guard alone leaves open (a test whose fake echoes the pre-write value fails). (b) the
   quiesce phase times out (a color never parks), so `cutover` stops `app-<color>` after the quiesce
   timeout, and an abort that had hard-stopped the old color `docker compose start`s it before
   re-promoting (a test asserting a stopped old color is restarted, not just written to the file); a
   retried `cutover <target>` likewise `docker compose start`s a target the quiesce had hard-stopped
   before promoting it (a test asserting the stopped target is restarted, not only the old color). (c)
   the ingress reload fails at step 3, so `cutover` restores the ingress upstream file to the old color
   before the abort quiesce, and the file matches the running config at the end.
6. **Session survives; reads return after the pause.** e2e (mock IdP): log in, run a cutover; a read
   issued after the cutover completes returns `2xx` and authenticates on the same `_sensable` cookie
   that was set before the cutover (the session is not lost). During the pause reads may `503`; the
   criterion is that they recover and the cookie still works, not that they never `503`.
7. **SSE resumes after the pause, by the app's own retry.** e2e: hold an `/api/v1/events` stream across
   a cutover. When the old color demotes it ends the stream, so the browser first sees a clean stream
   end, not a `503`; recovery is the client's own retry, by either path `state.svelte.ts` provides, the
   `EventSource` native `retry` (~5 s) or the `reconnect()` loop on a `CLOSED` stream (~10 s), with a
   `503` during the pause on each attempt until the ingress repoints. The criterion is that the stream
   resumes receiving live events from the new color after the pause on the app's own cadence, not
   within `worker_shutdown_timeout` and not by nginx reconnecting it. A stream held to the old color
   stops delivering events once that color parks. (Falsified if it never resumes.)
8. **Ingress posture.** tests/ci and an `nginx -t` run on the generated config under the hardened
   flags: the `ingress` service publishes no host port; the config carries the SSE directives, the
   variable upstream + `resolver`, `worker_shutdown_timeout`, and a `proxy_pass` whose upstream is a
   server-written color. Because `nginx -t` checks only syntax, "no client input feeds the upstream" is
   a textual assertion: `set $upstream` names none of `$http_`, `$arg_`, `$cookie_` or `$host`. It
   forwards `X-Pomerium-Jwt-Assertion` unchanged and adds no `X-Forwarded-*`/`real_ip`; `active_color`
   is a read-only mount in each app service, and no app service mounts `./data/ingress`.
9. **Skip-upgrade-when-ahead.** Unit on the migration step against a real database: a fresh database
   upgrades to head; a database at head is a no-op; a database behind head upgrades; a database stamped
   with a revision the image's scripts do not contain is **not** upgraded and does not raise, and the
   read-only probe reports it `ahead`. (Prove red: the current unconditional `command.upgrade` raises
   `Can't locate revision` on the ahead database.) And **crash-safety**: a migration killed partway (an
   exception raised inside the migration step) leaves the schema at its prior stamped revision, not half
   applied, and a re-run upgrades cleanly to head. The assertion runs on each configured backend, so it
   exercises the backend's transactional-DDL hook rather than any one dialect. (Prove red on SQLite:
   without the hook, the half-applied tables survive the rollback and the re-run fails on
   `table already exists`.)
10. **Commands.** tests/ci (fakes of `docker`/`compose`): `standup` creates only the idle color, runs
    no migration, reports `pending`/`current`/`ahead` from the read-only probe, and refuses the
    already-active color; `up` starts one
    color with the operator's profiles preserved and does not reset the ingress upstream, and on a
    neutral `active_color` recovers the color from the ingress upstream file and writes it back (falling
    back to `blue` only when that file names nothing usable); `status`/`down` see both; `retire` removes
    the idle color and refuses to remove the active one.
11. **#150.** `setup`/`check`/`pair` use the `.env` values for image, version and base topic. (tests
    that set them only in a fake `.env` and assert the commands use them.)
12. **First rollout.** tests/ci: the one-time upgrade stops and removes the old `app` container
    **before** it starts `app-blue` (asserted on the order of the fake `docker`/`compose` calls, so no
    two-writer overlap), leaves no orphaned `app` container, Pomerium's rendered routes target the
    ingress, and the ingress points at the active color.

## Out of scope

* No change to Pomerium's auth, routes policy, IdP or TLS; only the upstream host the app routes
  target, and only at the one-time first rollout.
* No multi-writer storage. This guarantees one writer; it does not make SQLite take two. The parked
  write refusal holds on the `timescale` profile too (correct there, though Postgres would tolerate more).
* No automatic health-based failover and no promotion when the active color crashes: `cutover` is
  operator-run, with the abort path above. A crashed active leaves the ingress on a dead upstream until
  the operator runs `up`/`cutover`.
* **No zero downtime.** Reads and writes both `503` during the pause (the old color's teardown plus the
  target's migration and startup); only the session is preserved (Decision B). An earlier draft aimed
  at uninterrupted reads and could not hold single-writer.
* No blue/green for Mosquitto, Zigbee2MQTT, the simulator, Pomerium or Timescale. Only the app.
* No contract (destructive) migrations in a blue/green release; they wait for a later release.

## <a id="deferred"></a>Deferred

* Asset and API skew during a switch: a browser holding the old PWA's hashed assets or an old service
  worker precache list may request paths the new image no longer serves until it reloads. File an issue
  if it bites; the service worker and hashed assets make it self-healing on reload in the common case.
  Filed as [#232](https://github.com/sjlxndr/sensable/issues/232).
* A pre-migration backup as a second safety net. The backend transactional-DDL hook
  ([Migrations and rollback](#migrations-and-rollback)) already rolls back a *killed* migration; a
  snapshot taken before each migrate would additionally guard a migration that applies cleanly but is
  itself wrong, at the cost of a backup on every cutover. Filed as
  [#233](https://github.com/sjlxndr/sensable/issues/233), and taken by `cutover` only when the
  target will migrate ([cutover-backup.md](cutover-backup.md)).

## Assumptions

* The web PWA ships inside the app image (AGENTS.md: the `Dockerfile` also builds `web/`), so app
  blue/green covers the web; no separate web service. `EventSource` reconnect after the pause is
  acceptable and is not a lost session.
* The role poll interval is ~1 s (the order of `pomerium-render`'s 2 s poll); the exact value is an
  implementation detail, not a criterion, except that criteria 3 and 4 are met "within a poll" and
  criterion 7 on the app's own retry cadence (its native `EventSource` `retry`, ~5 s, or the
  `reconnect()` loop, ~10 s), not within `worker_shutdown_timeout`.
* The ingress listens on `:8000`, so the only change in `config_text` is the host name.
* Under `lan-only` (no Pomerium), `LanOnlyVerifier` sees the ingress as the client peer, an in-range
  address, the same effect the proxy has today; the lan-only topology is otherwise unchanged.
* The old and the new color never open the database at once: the old color closes storage when it goes
  parked in the quiesce phase, confirmed before the target promotes and opens it. SQLite's
  `busy_timeout=5000` covers only the brief overlap of a process still closing while another opens, not
  two live writers.
* Migration history is linear (one head), so a revision the image's scripts cannot resolve means the
  database is ahead of the image, not on a divergent branch.
* `data/deploy/active_color` is under `data/`, so `./sensable backup` carries it and `restore` brings
  back the `active_color` that was current at the backup; `up` then derives the ingress upstream from
  it, and on a neutral value recovers the color from the ingress upstream file, falling back to the
  default `blue`.
* Migration crash-safety is achieved by making the migration transactional per backend, through a
  backend-provided hook, not by a pre-migration backup (decision, PR #223): SQLite supports
  transactional DDL once the pysqlite autocommit is suppressed, so the hook is cheap and localized, and
  the indirection keeps it adaptable to another backend rather than hard-wiring SQLite. A backup as a
  second net is taken by `cutover` when the target will migrate
  ([cutover-backup.md](cutover-backup.md)).

## Threat model

The ingress is a new hop for data that already crossed Pomerium, not a new input source: end-user HTTP
reaches it only through Pomerium on the authenticated path, and the app still verifies the JWT
signature, so a client-forged `X-Pomerium-Jwt-Assertion` fails as today. Its exposure equals the `app`
service's today: the `edge` network also holds `zigbee2mqtt` (a third-party image) and `cloudflared`,
any of which can reach `ingress:8000` as they can reach `app:8000` now; this is preserved, not
introduced. What the ingress and the role file add that must be refused, each an acceptance criterion
with a test:

* **No host-published port** on the ingress, so it is never reachable from off the Docker networks.
  (criterion 8)
* **No client-controlled upstream.** `$upstream` is set from the server-written color alone; no request
  header or path selects it. `nginx -t` cannot show this, so criterion 8 asserts it textually: `set
  $upstream` names none of `$http_`, `$arg_`, `$cookie_` or `$host`. (criterion 8)
* **The identity header is passed through unchanged**, and no `X-Forwarded-*` or `real_ip` trust is
  added that could let a client spoof a source address to `LanOnlyVerifier`. (criterion 8)
* **A compromised app cannot flip roles, nor edit the ingress**: `active_color` is a read-only mount in
  the app containers and is written only on the host, and no app service mounts `./data/ingress` at
  all, so a compromised app cannot rewrite the ingress config either. (criterion 8)
* **A parked container refuses every non-health route**, so a container that is not the active color
  cannot be driven to write, `ensure_user` included. (criteria 2 and 4)

CI already runs the stack's dependency and secret scanning (gitleaks in pre-commit and the local
suite; `pip-audit --skip-editable` in the suite), so this change adds no scanning gap.
