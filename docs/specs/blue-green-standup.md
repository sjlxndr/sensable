<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: blue/green standup, switch cleanly without losing the session

Status: draft

## Requirement

The owner, 2026-12-09: "build a blue/green standup process so that I switch cleanly between old
and new containers and don't lose my session. will need coordination with the web service and/or
pomerium", amended the same session: "We might not need to mess with pomerium if we put an nginx
container we control in front."

Deploy a new app image beside the running one, confirm it comes up fully before any traffic moves
to it, switch to it without interrupting reads or logging the operator out, and retire the old one,
with exactly one container writing the database or the broker at every instant.

## Audience

Whoever implements or reviews this change, and later whoever operates an upgrade, writes a database
migration, or changes the stack's front edge. It says what `parked`, `active` and `demoted` mean for
an app container, how exactly one container writes at a time across a handoff, how traffic moves
between colors, what a release's migration may and may not do, and which `./sensable` commands drive
the sequence. It assumes [config-reload.md](config-reload.md) (how a changed file reaches a running
container), [ADR-0005](../adr/0005-auth-pomerium-pluggable-idp.md) (the app verifies identity, it
holds no session), [ADR-0025](../adr/0025-pomerium-config-rendered-by-its-own-container.md) and
[ADR-0032](../adr/0032-blue-green-app-behind-a-controlled-ingress.md).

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
pause row. And `Storage.open` (`app/src/sensable/storage/repo.py`) runs `migrate.upgrade` on every
start. Three facts force a single writer and shape the standup:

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
  *parked* rather than fully initialized (below).

## The three container states {#states}

Role is derived, not stored on the container: a container is **active** when its immutable
`SENSABLE_COLOR` equals `data/deploy/active_color`, otherwise it is not. "Not active" has two
in-memory situations, by how the container got there:

* **parked** (owner: the idle color at `standup`, which has never been active this run). The lifespan
  builds **no** services, opens no storage, runs no migration, connects no MQTT, starts no writers. It
  answers `/healthz` (the process is up and the image is valid) and `/readyz` (reporting
  `role: parked`, not ready), and answers every other route `503`. The role watcher runs. This is the
  quiet state that makes a standup safe: it touches neither the database nor the users file.
* **active**. The lifespan (or a promotion) builds services, migrates to head, starts ingest and the
  four writers, and serves the whole API.
* **demoted** (owner: a color that *was* active and has just handed off). It **keeps** its built
  services so it can go on serving reads during the handoff window, but it has stopped the writers,
  closed its MQTT connection, and now refuses every state-changing API request (any `/api/` request
  whose method is in `UNSAFE`) with `503` and a `Retry-After`. That refusal is checked **before** the
  CSRF check in `SecurityMiddleware`. It does not rebuild and does not migrate.

Only an **active** container ever writes the database or holds the MQTT identity. A `parked` one
cannot (it has no services); a `demoted` one does not (writers stopped, writes refused). That is the
single-writer guarantee. Every promotion builds services afresh and reloads site config, so a
long-parked or demoted color promotes on current data rather than stale memory; `stop_active` stops
the workers but leaves storage open, which a demoted color needs for reads, and storage closes only
at process shutdown.

`readyz` reports the settled role, not the role the file asks for: it reports `active` only once the
build, migration and worker start have completed, and `demoted`/`parked` only once the workers are
stopped. `./sensable` waits on this settled report, so it never treats a half-finished transition as
done. For a `demoted` or `active` container readiness keeps its current meaning (database and, when
active, MQTT); a `parked` container is never ready.

## Role from one watched file {#active-color}

`data/deploy/active_color` holds `blue` or `green`. Each container reads it at start and watches it
(polling, as `pomerium-render` polls), and moves itself between states when it changes, without a
restart. The file is mounted **read-only** into the app containers and written only by `./sensable`
on the host (atomically, by rename); `./data/deploy` is mounted as a directory, read-only, not a
single file, so the renamed file's new inode is visible to the watcher, the lesson `config-reload.md`
records for Pomerium. A missing, empty or
unrecognized value leaves every container not-active (`parked` if never built, `demoted` if it was):
the safe failure. `sensable setup` creates it (default `blue`) if absent, and `./sensable` never lets
it and the ingress upstream disagree (below).

## The switch runs through a controlled ingress, not Pomerium

A new `ingress` service (nginx we configure) sits between Pomerium and the app on the `edge` network.
Pomerium's routes target `http://ingress:8000` once (set in `config_text`); after the first rollout no
switch changes Pomerium. The ingress proxies to the active color; a switch rewrites its upstream and
reloads it (`nginx -s reload`, a graceful drain). The auth layer is untouched per switch. Details of
the ingress container are in [The ingress](#ingress).

### The cutover is a two-phase handoff {#handoff}

One file polled independently cannot by itself make the handoff atomic, so `./sensable cutover` drives
the phases in order and waits for each to settle (per [the settled-role rule](#states)) rather than
writing the file and walking away:

1. **Demote the old active.** Write `active_color` to the target. The old color's watcher stops its
   writers, closes MQTT, and begins refusing writes, keeping its services for reads. `./sensable`
   waits until it reports settled `demoted`. No color ingests or writes during this gap.
2. **Promote the target.** The target (parked) builds services, migrates to head, then starts ingest
   and the writers. `./sensable` waits until it reports settled `active` and ready. Because the old
   color is already demoted, the target is the sole writer while it migrates.
3. **Switch traffic.** Rewrite the ingress upstream to the target and `nginx -s reload`. Reads move to
   the target; the old worker drains within `worker_shutdown_timeout`, so held SSE streams reconnect
   to the target.

Reads are not interrupted: through phases 1 and 2 the old color serves them, from phase 3 the target
does. They are served from the demoted color's frozen in-memory view during phases 1 and 2 (database
queries stay live; the SSE stream carries only keepalives, no new events, until phase 3 plus the
drain), so they are uninterrupted but briefly stale, not fresh. Writes are refused (`503`, retryable)
from phase 1 until phase 3; the web client retries. Ingest pauses for the same window. That window is
**as long as the target's migration and startup take**, not a fixed few seconds, and is the price of
the single-writer guarantee on a shared database.

**Abort.** Each phase has a timeout (default a few minutes, enough for a migration; a `./sensable`
flag overrides it). If the target fails to reach settled `active` and ready within it, or the ingress
reload fails, `./sensable` aborts **in order**: it writes `active_color` back to the old color and
first stands the target down, waiting until the target reports settled `demoted` or `parked` (its
promotion is cancellable, so a slow migration does not keep writers running), and only then waits for
the old color to resettle `active` (its migration is a no-op, the database being at or past its head)
and leaves the ingress on the old color. Standing the target down before re-promoting the old color is
what keeps the single-writer invariant through an abort. If the old color also fails to resettle,
`./sensable` stops and reports rather than leaving a half state; recovering it is a manual
`up`/`cutover`.

### The commands

`./sensable standup [color]`: build or pull the `.env` image, create the idle color beside the active
one with `docker compose up -d --no-deps app-<color>` (only that service, so Pomerium, the renderer
and the ingress are untouched). It comes up `parked`, because `active_color` still names the other
color, so it neither migrates nor writes. It runs the image pinned to that color's own version
variable (below), so standing up a new tag for one color never moves the other. `standup` verifies it
answers `/healthz` (the container runs on the new image) and, with a read-only CLI probe of the
image's Alembic head against the database (the parked process opens no storage), reports when a
migration will run at cutover. The new image is fully exercised, build, migration and all, at
promotion in the next step, before any traffic moves to it.

`./sensable cutover [color]`: the three phases of [the handoff](#handoff), with the abort path.

`./sensable retire [color]`: stop and remove the now-demoted old color. Until then, `cutover` back to
it is the rollback, within the limits in [Migrations and rollback](#migrations-and-rollback).

`./sensable up` brings up the active color named by `active_color` (default `blue`), the ingress, and
the rest of the stack, not both colors. It runs setup first; setup and `up` derive the ingress
upstream from `active_color` and never reset it to a fixed color, so a plain `up` cannot disagree with
`active_color`. `./sensable down`, `status` and `logs` see both colors. `./sensable status` shows each
color's presence, state, image version, the `active_color`, and the color the ingress points at, and
warns if the ingress upstream and `active_color` disagree.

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

Decision A (owner, 2026-12-09): blue/green supports releases that carry a migration, under a
discipline.

* **Migration runs at promotion, on the active container only.** A `parked` container does not
  migrate, so a `standup` never touches the shared schema. At promotion the target is the sole writer
  (the old color is already demoted), so its `migrate.upgrade` runs without a second writer present.
* **Migrations are expand-contract (backward-compatible).** A release's migration only adds: new
  tables, nullable or defaulted columns, new indexes. The demoted old color (old code) keeps serving
  reads against the freshly expanded schema during the handoff, and a `cutover` back to it is a real
  rollback. Destructive or renaming ("contract") steps wait for a later release, after the color that
  needed the old shape is retired. This discipline is recorded here, in ADR-0032, and in AGENTS.md.
* **The new code never reads the old schema.** Because the parked color does not serve app reads and
  migrates before it serves anything at promotion, the new image never queries a schema older than its
  own. (That is the direction expand-contract does *not* cover, so the parked state is what makes it
  safe.)
* **A genuinely breaking release is forward-only.** When a release cannot keep the old color working,
  it is not a blue/green deploy: the operator takes a backup (`./sensable backup`) and recreates in
  place (the current `./sensable up` path, a brief downtime), and `cutover` back is not offered.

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
  `set $u app-<color>:8000; proxy_pass http://$u;`, with no URI part so the request path passes
  through). That re-resolves when the active color's container is recreated and lets the ingress start
  before the color is in DNS instead of exiting with "host not found".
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
  standup that bumps one color's tag does not move the other.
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
   role derived from them, with missing/invalid leaving a container not-active.
2. The three states ([parked/active/demoted](#states)) and a runtime role watcher that moves between
   them without a restart: promote (build services, migrate, start ingest and the four writers),
   demote (stop them, close MQTT, keep services for reads, refuse writes). The lifespan is factored so
   its active-start and its stop are the same `start_active`/`stop_active` the watcher uses; a parked
   start builds nothing.
3. A demoted container refuses `UNSAFE` `/api/` methods with `503` + `Retry-After`, ahead of the CSRF
   check; a parked container `503`s all non-health routes. `readyz` gains a parked branch (it reads no
   `svc`), reports the **settled** role, is never ready for a non-active container, and keeps its
   database+MQTT meaning for active.
4. `compose.yaml`: `app-blue`/`app-green` from one anchor (profiles `blue`/`green`); a hardened
   `ingress` nginx on `edge` with no host port; the caller updates in [Callers](#callers).
5. `pomerium.py`: the app routes target `http://ingress:8000`.
6. The ingress `nginx.conf` in `data/ingress`, generated by setup, meeting [The ingress](#ingress):
   own full config, variable upstream + resolver, SSE settings, `worker_shutdown_timeout`, tmpfs
   pid/temp, identity header passed through, `client_max_body_size 25m`.
7. `./sensable` verbs `standup`, `cutover` (two-phase handoff + abort), `retire`, `status`; `up` starts
   one color and never resets the ingress upstream away from `active_color`; a small `sensable`
   readiness/role probe `./sensable` polls via `docker compose exec`.
8. Migration at promotion on the active only; the expand-contract rule, documented in the spec,
   ADR-0032 and AGENTS.md.
9. **Folds #150**: `cmd_setup`, `cmd_check` and `cmd_pair` read `SENSABLE_IMAGE`, `SENSABLE_VERSION`
   and `SENSABLE_MQTT_BASE_TOPIC` from `.env`/`data/app.env`, not the invoking shell.

### Acceptance criteria

Each names a test shape.

1. **Role from file.** Unit: `SENSABLE_COLOR` equal to `active_color` resolves active; differing
   resolves not-active; missing/empty/`"purple"` resolves not-active. (test the resolver directly.)
2. **Parked writes and migrates nothing.** Integration: start a container whose color is not the
   `active_color` with a storage double that records calls; `migrate.upgrade` is not called, no row is
   written, `data/app/users` is unchanged, `transports.connected` is False, `/healthz` is 200,
   `/readyz` reports `parked` and not-ready, and `GET`/`POST /api/...` both return `503`.
3. **Promotion builds, migrates, starts; and rebuilds fresh.** Integration: flip `active_color` to a
   parked container's color; within a poll it migrates, builds, `transports.connected` becomes True,
   the writers run, `/readyz` reports settled `active`, and its registry reflects a device row written
   to the database after it started (proving a fresh build). Its MQTT connects only after a previously
   active container in the test has disconnected (no overlap). A demoted container re-promoted
   (rollback) also rebuilds fresh and restarts its workers.
4. **Demotion keeps reads, stops writes.** Integration: flip `active_color` away; the writers stop,
   MQTT disconnects, `GET /api/...` still serves, `POST /api/...` returns `503` ahead of any CSRF 403,
   and `/readyz` reports settled `demoted`.
5. **One writer across the handoff (orchestration).** Unit on `cutover` with `docker compose` fakes:
   it writes `active_color`, waits for the old to report settled `demoted`, only then treats the target
   as promotable, waits for settled `active`+ready, only then reloads the ingress. A reordering
   (promote before demote settled) fails the test. The abort path: a target that never settles active
   within the phase timeout makes `cutover` first stand the target down to settled `demoted`/`parked`,
   then resettle the old color `active`, then leave the ingress on the old color; a test that skips
   standing the target down (so two colors could write at once) fails.
6. **Reads survive, session survives.** e2e (mock IdP): log in, hold a GET reader, run a cutover; the
   reader sees **zero non-2xx responses** across the switch, and a request after cutover still
   authenticates on the same `_sensable` cookie.
7. **SSE reconnects to the new color.** e2e: hold an `/api/v1/events` stream across a cutover; it
   reconnects and resumes receiving live events within `worker_shutdown_timeout`. (Falsified if it
   stays on the old color receiving only keepalives.)
8. **Ingress posture.** tests/ci and an `nginx -t` run on the generated config under the hardened
   flags: the `ingress` service publishes no host port; the config carries the SSE directives, the
   variable upstream + `resolver`, `worker_shutdown_timeout`, and a `proxy_pass` whose upstream is a
   server-written color with no request header or path feeding `$u`; it forwards
   `X-Pomerium-Jwt-Assertion` unchanged and adds no `X-Forwarded-*`/`real_ip`; `active_color` is a
   read-only mount in each app service. (string-match alone is not enough, hence `nginx -t`.)
9. **Commands.** tests/ci (fakes of `docker`/`compose`): `standup` creates only the idle color, runs no
   migration, and reports a pending migration when the image's Alembic head is ahead; `up` starts one
   color with the operator's profiles preserved and does not reset the ingress upstream; `status`/`down`
   see both; `retire` removes the idle color.
10. **#150.** `setup`/`check`/`pair` use the `.env` values for image, version and base topic. (tests
    that set them only in a fake `.env` and assert the commands use them.)
11. **First rollout.** tests/ci: the one-time upgrade leaves no orphaned `app` container (`up` passes
    `--remove-orphans`), Pomerium's rendered routes target the ingress, and the ingress points at the
    active color.

## Out of scope

* No change to Pomerium's auth, routes policy, IdP or TLS; only the upstream host the app routes
  target, and only at the one-time first rollout.
* No multi-writer storage. This guarantees one writer; it does not make SQLite take two. The demoted/parked
  write refusal holds on the `timescale` profile too (correct there, though Postgres would tolerate more).
* No automatic health-based failover and no promotion when the active color crashes: `cutover` is
  operator-run, with the abort path above. A crashed active leaves the ingress on a dead upstream until
  the operator runs `up`/`cutover`.
* No zero-loss ingest and no zero write-downtime: an ingest gap and write-`503` window lasting the
  target's migration and startup are accepted (reads are not interrupted).
* No blue/green for Mosquitto, Zigbee2MQTT, the simulator, Pomerium or Timescale. Only the app.
* No contract (destructive) migrations in a blue/green release; they wait for a later release.

## Deferred

* Asset and API skew during a switch: a browser holding the old PWA's hashed assets or an old service
  worker precache list may request paths the new image no longer serves until it reloads. File an issue
  if it bites; the service worker and hashed assets make it self-healing on reload in the common case.

## Assumptions

* The web PWA ships inside the app image (AGENTS.md: the `Dockerfile` also builds `web/`), so app
  blue/green covers the web; no separate web service. `EventSource` reconnect on a drained stream is
  acceptable and is not a lost session.
* The role poll interval is ~1 s (the order of `pomerium-render`'s 2 s poll); the exact value is an
  implementation detail, not a criterion, except that criteria 3, 4 and 7 are met "within a poll" /
  "within `worker_shutdown_timeout`".
* The ingress listens on `:8000`, so the only change in `config_text` is the host name.
* Under `lan-only` (no Pomerium), `LanOnlyVerifier` sees the ingress as the client peer, an in-range
  address, the same effect the proxy has today; the lan-only topology is otherwise unchanged.
* Two app containers open the same SQLite file under WAL with `busy_timeout=5000`, one writing (the
  active) while the other reads (the demoted); they are never both writing.
* `data/deploy/active_color` is under `data/`, so `./sensable backup` carries it and `restore` brings
  back the `active_color` that was current at the backup; `up` then derives the ingress upstream from
  it.

## Threat model

The ingress is a new hop for data that already crossed Pomerium, not a new input source: end-user HTTP
reaches it only through Pomerium on the authenticated path, and the app still verifies the JWT
signature, so a client-forged `X-Pomerium-Jwt-Assertion` fails as today. Its exposure equals the `app`
service's today: the `edge` network also holds `zigbee2mqtt` (a third-party image) and `cloudflared`,
any of which can reach `ingress:8000` as they can reach `app:8000` now; this is preserved, not
introduced. What the ingress and the role file add that must be refused, each an acceptance criterion
(8) with a test:

* **No host-published port** on the ingress, so it is never reachable from off the Docker networks.
* **No client-controlled upstream.** `$u` is set from the server-written color alone; no request
  header or path selects it.
* **The identity header is passed through unchanged**, and no `X-Forwarded-*` or `real_ip` trust is
  added that could let a client spoof a source address to `LanOnlyVerifier`.
* **A compromised app cannot flip roles**: `active_color` is a read-only mount in the app containers
  and is written only on the host.

CI already runs the stack's dependency and secret scanning (gitleaks in pre-commit and the local
suite; `pip-audit --skip-editable` in the suite), so this change adds no scanning gap.
