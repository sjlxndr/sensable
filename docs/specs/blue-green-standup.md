<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: blue/green standup, switch cleanly without losing the session

Status: draft

## Requirement

The owner, 2026-12-09: "build a blue/green standup process so that I switch cleanly between old
and new containers and don't lose my session. will need coordination with the web service and/or
pomerium", amended the same session: "We might not need to mess with pomerium if we put an nginx
container we control in front."

Deploy a new app image beside the running one, confirm it comes up fully before any traffic moves
to it, switch to it without logging the operator out, and retire the old one, with exactly one
container writing the database or the broker at every instant. A brief read and write interruption
during the switch is accepted (Decision B below); the session is never interrupted.

## Audience

Whoever implements or reviews this change, and later whoever operates an upgrade, writes a database
migration, or changes the stack's front edge. It says what `parked` and `active` mean for an app
container, how exactly one container writes at a time across a handoff, how traffic moves between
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

## The two container states {#states}

Role is derived, not stored on the container: a container is **active** when its immutable
`SENSABLE_COLOR` equals `data/deploy/active_color`, and otherwise it is **parked**.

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

Only an **active** container ever writes the database or holds the MQTT identity; a `parked` one
cannot, because it has no services and refuses every non-health route. That is the single-writer
guarantee, enforced by construction rather than by a write-refusing middleware layered over a
still-built container. Every promotion builds services afresh and reloads site config, so a
long-parked color promotes on current data rather than stale memory; demotion tears the services
fully down (workers stopped, MQTT closed, storage closed), leaving the container `parked` and present
for a later promotion, which is what a `cutover` back uses as a rollback.

There is deliberately no third "serve stale reads while handing off" state. Reads are not kept live
across the switch (Decision B); the container is either serving everything (active) or serving only
health (parked).

`readyz` reports the settled role, not the role the file asks for: it reports `active` only once the
build, migration and worker start have completed, and `parked` only once any prior services are torn
down. `./sensable` waits on this settled report, so it never treats a half-finished transition as
done. A `parked` container is never ready; an `active` one keeps readiness's current meaning
(database, and MQTT connected).

## Role from one watched file {#active-color}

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

### The cutover quiesces, promotes, then switches {#handoff}

`blue` and `green` are separate processes in separate containers. Their only shared signal is
`active_color`, and each has only its own view of it; an in-process lock cannot coordinate the two.
So the handoff is serialized by `./sensable` on the host, which writes the file and **waits for a
confirmed state** (per [the settled-role rule](#states)) before the next write, rather than writing
once and letting both colors race off the same value. A single write that named the target directly
would tell the old color to stand down and the new color to come up at the same instant, with nothing
proving the old one stopped writing before the new one started. The neutral phase is what removes that
race:

1. **Quiesce.** Write `active_color` to the neutral value. The old (active) color's watcher stops its
   writers, closes MQTT, closes storage, and goes `parked`; the idle color stays `parked`. `./sensable`
   waits until the old color reports settled `parked`. **No container is active, so none writes**, and
   this is proven before the next step rather than hoped.
2. **Promote the target.** Write `active_color` to the target. The target (parked) builds services,
   migrates the database if it is behind, then starts ingest and the writers. `./sensable` waits until
   it reports settled `active` and ready. The old color stays `parked` (the file names the target, not
   it). Because step 1 was confirmed, the target is the sole writer from the moment it opens storage.
3. **Switch traffic.** Rewrite the ingress upstream to the target and `nginx -s reload`. Reads and
   writes resume against the target; held `/api/v1/events` streams drop and the browser's `EventSource`
   reconnects to the target.

The ingress points at the old color until step 3, and the old color is `parked` from step 1, so from
step 1 until step 3 the ingress has no active upstream and every non-health request returns `503`
(reads included). That is the brief pause of Decision B: its length is the old color's teardown plus
the target's migration and startup. The session is untouched throughout (it lives in Pomerium), and
writes that `503` are retried by the caller.

**Abort.** Each phase has a timeout (default a few minutes, enough for a migration; a
`SENSABLE_CUTOVER_TIMEOUT` override). If the target fails to reach settled `active` and ready within
it, or the ingress reload fails, `./sensable` aborts: it writes `active_color` back to the old color
and waits until the old color reports settled `active`, leaving the ingress on the old color (where it
still points). The old color re-promotes against a database the target may already have migrated ahead
of the old image; [skip-upgrade-when-ahead](#migrations-and-rollback) is what lets it start instead of
crashing. The target, if it was mid-promotion, is stood down safely by its **cancel check**: after
building and migrating, and before it starts any writer or takes the MQTT identity, a promotion
re-reads `active_color` under its own lock, and if it no longer names this color it closes storage and
stays `parked` rather than becoming a second writer. So an aborted target completes or abandons its
migration but never ingests or writes application data. If the old color also fails to resettle
`active`, `./sensable` stops and reports rather than leaving a half state; recovering it is a manual
`up`/`cutover`.

### The commands

`./sensable standup [color]`: build or pull the `.env` image, create the idle color beside the active
one with `docker compose up -d --no-deps app-<color>` (only that service, so Pomerium, the renderer
and the ingress are untouched). It comes up `parked`, because `active_color` still names the other
color, so it neither migrates nor writes. It runs the image pinned to that color's own version
variable (below), so standing up a new tag for one color never moves the other. `standup` verifies it
answers `/healthz` (the container runs on the new image) and, with a read-only CLI probe of the
image's Alembic head against the database (the parked process opens no storage), reports whether a
cutover will migrate: `pending` when the database is behind the image, `current` when it is at the
image's head, and `ahead` when the database carries a revision this image does not know (a newer image
ran it; a cutover would [skip the upgrade](#migrations-and-rollback)). The new image is fully
exercised, build, migration and all, at promotion in the next step, before any traffic moves to it.

`./sensable cutover [color]`: the three steps of [the handoff](#handoff), with the abort path.

`./sensable retire [color]`: stop and remove the now-parked old color. Until then, `cutover` back to
it is the rollback, within the limits in [Migrations and rollback](#migrations-and-rollback).

`./sensable up` brings up the active color named by `active_color` (default `blue`), the ingress, and
the rest of the stack, not both colors. It runs setup first; setup and `up` derive the ingress
upstream from `active_color` and never reset it to a fixed color, so a plain `up` cannot disagree with
`active_color`. If `active_color` is neutral (an interrupted cutover), `up` treats it as the default
`blue`. `./sensable down`, `status` and `logs` see both colors. `./sensable status` shows each color's
presence, state, image version, the `active_color`, and the color the ingress points at, and warns if
the ingress upstream and `active_color` disagree.

### The first rollout is a one-time step

Moving an existing deployment onto this feature changes Pomerium's app routes from `http://app:8000`
to `http://ingress:8000` once, a single Pomerium config rewrite and a brief blip, done by `./sensable
up` on the upgraded stack, which also stops and removes the old single `app` container: it is an
orphan under the new names, and left running it would ingest as a second writer, so `up` passes
`--remove-orphans`. After it, `config_text`'s app target is the constant ingress host, so a
later version bump does not rewrite Pomerium (the indirection is what removes per-deploy Pomerium
churn). `pomerium-render` runs the app image; because its rendered output no longer varies with the
app version, recreating it on a new image does not change Pomerium's config.

## Migrations and rollback {#migrations-and-rollback}

* **Migration runs at promotion, on the active container only.** A `parked` container does not
  migrate, so a `standup` never touches the shared schema. At promotion the target is the sole writer
  (the old color is parked, confirmed in the quiesce phase), so its migration runs without a second
  writer present.
* **Promotion upgrades only when the database is behind the image (skip-upgrade-when-ahead).** The
  migration step resolves the database's current Alembic revision against the image's own migration
  scripts. If the revision is unknown to the image, the database is **ahead** of it (a newer image ran
  a migration this image does not carry), and the step runs no upgrade and leaves the schema as it is.
  Otherwise it upgrades to the image's head, which is a no-op when already there. Alembic's own
  `command.upgrade` to head raises `Can't locate revision` against an ahead database rather than
  treating it as a no-op (confirmed by probe, PR #223), so the skip is a deliberate check before that
  call, not a property of Alembic. A fresh (empty) database upgrades from scratch as today.
* **Migrations are expand-contract (backward-compatible).** A release's migration only adds: new
  tables, nullable or defaulted columns, new indexes. This is what makes skip-upgrade-when-ahead a
  *correct* rollback: a `cutover` back to the old image leaves the newer schema in place and runs the
  old code against it, and the old code works because the added shapes are ones it simply does not use.
  Destructive or renaming ("contract") steps wait for a later release, after the color that needed the
  old shape is retired. This discipline is recorded here, in ADR-0032, and in AGENTS.md.
* **The new code never reads a schema older than its own.** Because the parked color does not serve app
  reads and migrates (when behind) before it serves anything at promotion, the new image never queries
  a schema older than its own.
* **A genuinely breaking release is forward-only.** When a release cannot keep the old color working
  against the new schema, it is not a blue/green deploy: the operator takes a backup
  (`./sensable backup`) and recreates in place (the current `./sensable up` path, a brief downtime),
  and `cutover` back is not offered.

## The ingress {#ingress}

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
  container's own uid (equivalently `docker kill -s HUP`). `worker_shutdown_timeout 30s` makes a reload
  close drained workers' lingering connections, so a held `/api/v1/events` stream reconnects to the new
  color within 30 s.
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

## Compose changes and the callers of the `app` service {#callers}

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
   without a restart: promote (build services, migrate if behind, start ingest and the four writers,
   with a cancel check before the writers start) and demote (stop them, close MQTT, close storage, go
   parked). The lifespan is factored so its active-start and its stop are the same `start_active`/
   `stop_active` the watcher uses; a parked start builds nothing.
3. A parked container `503`s every non-health route (`GET` and `UNSAFE` alike), ahead of the CSRF
   check, so no request reaches `ensure_user` or any writer. `readyz` gains a parked branch (it reads
   no `svc`), reports the **settled** role, is never ready when parked, and keeps its database+MQTT
   meaning for active.
4. `compose.yaml`: `app-blue`/`app-green` from one anchor (profiles `blue`/`green`); a hardened
   `ingress` nginx on `edge` with no host port; the caller updates in [Callers](#callers).
5. `pomerium.py`: the app routes target `http://ingress:8000`.
6. The ingress `nginx.conf` in `data/ingress`, generated by setup, meeting [The ingress](#ingress):
   own full config, variable upstream + resolver, SSE settings, `worker_shutdown_timeout`, tmpfs
   pid/temp, identity header passed through, `client_max_body_size 25m`.
7. `./sensable` verbs `standup`, `cutover` (quiesce/promote/switch + abort), `retire`, `status`; `up`
   starts one color and never resets the ingress upstream away from `active_color`; a small `sensable`
   readiness/role probe `./sensable` polls via `docker compose exec`.
8. Migration at promotion on the active only, skip-upgrade-when-ahead, and the expand-contract rule,
   documented in the spec, ADR-0032 and AGENTS.md.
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
   previously parked container re-promoted also rebuilds fresh. And the cancel check: if `active_color`
   is flipped away during a promotion's build/migrate, before the writers start, the container ends
   `parked` with `transports.connected` False and no writer running (a test that removes the cancel
   check sees the writers start).
4. **Demotion to parked, no writer left.** Integration: flip `active_color` to neutral on an active
   container; the writers stop, MQTT disconnects, storage closes, `GET` and `POST /api/...` both return
   `503`, and `/readyz` reports settled `parked`.
5. **One writer across the handoff (orchestration).** Unit on `cutover` with `docker compose` fakes:
   it writes the neutral value, waits for the old color to report settled `parked`, only then writes
   the target, waits for settled `active`+ready, only then reloads the ingress. A reordering (writing
   the target before the old color is confirmed parked) fails the test. The abort path: a target that
   never settles active within the phase timeout makes `cutover` write the old color back and wait for
   it to resettle `active`, leaving the ingress on the old color; a test that asserts the old color is
   not re-promoted until after the neutral/target handling fails if the order is wrong.
6. **Session survives; reads return after the pause.** e2e (mock IdP): log in, run a cutover; a read
   issued after the cutover completes returns `2xx` and authenticates on the same `_sensable` cookie
   that was set before the cutover (the session is not lost). During the pause reads may `503`; the
   criterion is that they recover and the cookie still works, not that they never `503`.
7. **SSE reconnects to the new color.** e2e: hold an `/api/v1/events` stream across a cutover; after
   the pause it reconnects and resumes receiving live events from the new color within
   `worker_shutdown_timeout` of the ingress reload. (Falsified if it never resumes.)
8. **Ingress posture.** tests/ci and an `nginx -t` run on the generated config under the hardened
   flags: the `ingress` service publishes no host port; the config carries the SSE directives, the
   variable upstream + `resolver`, `worker_shutdown_timeout`, and a `proxy_pass` whose upstream is a
   server-written color with no request header or path feeding `$upstream`; it forwards
   `X-Pomerium-Jwt-Assertion` unchanged and adds no `X-Forwarded-*`/`real_ip`; `active_color` is a
   read-only mount in each app service. (string-match alone is not enough, hence `nginx -t`.)
9. **Skip-upgrade-when-ahead.** Unit on the migration step against a real database: a fresh database
   upgrades to head; a database at head is a no-op; a database behind head upgrades; a database stamped
   with a revision the image's scripts do not contain is **not** upgraded and does not raise, and the
   read-only probe reports it `ahead`. (Prove red: the current unconditional `command.upgrade` raises
   `Can't locate revision` on the ahead database.)
10. **Commands.** tests/ci (fakes of `docker`/`compose`): `standup` creates only the idle color, runs
    no migration, and reports `pending`/`current`/`ahead` from the read-only probe; `up` starts one
    color with the operator's profiles preserved and does not reset the ingress upstream; `status`/
    `down` see both; `retire` removes the idle color and refuses to remove the active one.
11. **#150.** `setup`/`check`/`pair` use the `.env` values for image, version and base topic. (tests
    that set them only in a fake `.env` and assert the commands use them.)
12. **First rollout.** tests/ci: the one-time upgrade leaves no orphaned `app` container (`up` passes
    `--remove-orphans`), Pomerium's rendered routes target the ingress, and the ingress points at the
    active color.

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

## Deferred

* Asset and API skew during a switch: a browser holding the old PWA's hashed assets or an old service
  worker precache list may request paths the new image no longer serves until it reloads. File an issue
  if it bites; the service worker and hashed assets make it self-healing on reload in the common case.

## Assumptions

* The web PWA ships inside the app image (AGENTS.md: the `Dockerfile` also builds `web/`), so app
  blue/green covers the web; no separate web service. `EventSource` reconnect after the pause is
  acceptable and is not a lost session.
* The role poll interval is ~1 s (the order of `pomerium-render`'s 2 s poll); the exact value is an
  implementation detail, not a criterion, except that criteria 3, 4 and 7 are met "within a poll" /
  "within `worker_shutdown_timeout`".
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
  it, treating a neutral value as the default `blue`.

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
  header or path selects it. (criterion 8)
* **The identity header is passed through unchanged**, and no `X-Forwarded-*` or `real_ip` trust is
  added that could let a client spoof a source address to `LanOnlyVerifier`. (criterion 8)
* **A compromised app cannot flip roles**: `active_color` is a read-only mount in the app containers
  and is written only on the host. (criterion 8)
* **A parked container refuses every non-health route**, so a container that is not the active color
  cannot be driven to write, `ensure_user` included. (criteria 2 and 4)

CI already runs the stack's dependency and secret scanning (gitleaks in pre-commit and the local
suite; `pip-audit --skip-editable` in the suite), so this change adds no scanning gap.
