<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: blue/green standup, switch cleanly without losing the session

Status: draft

## Requirement

The owner, 2026-12-09: "build a blue/green standup process so that I switch cleanly between old
and new containers and don't lose my session. will need coordination with the web service and/or
pomerium", amended the same session: "We might not need to mess with pomerium if we put an nginx
container we control in front."

Deploy a new app image beside the running one, verify it taking real reads, switch to it without
interrupting reads or logging the operator out, and retire the old one, with exactly one container
writing the database or the broker at every instant.

## Audience

Whoever implements or reviews this change, and later whoever operates an upgrade, writes a database
migration, or changes the stack's front edge. It says what "active" and "standby" mean for an app
container, how exactly one container writes at a time across a handoff, how traffic moves between
colors, what a release's migration may and may not do, and which `./sensable` commands drive the
sequence. It assumes [config-reload.md](config-reload.md) (how a changed file reaches a running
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
(rollup and prune), `remote.run` and `automations.run`. And `Storage.open`
(`app/src/sensable/storage/repo.py`) runs `migrate.upgrade` on every start. Three facts force a
single writer and shape the migration rule:

* **One MQTT identity.** Each connection uses `identifier=f"sensable-{self.kind}"`
  (`app/src/sensable/connections.py`), fixed, not per container. Two ingesting containers connect
  with the same client id, so the broker evicts one when the other connects; both reconnecting,
  they flap, each eviction triggering the other's backoff reconnect.
* **One SQLite writer.** This deployment stores to SQLite (`database_url` default
  `sqlite+aiosqlite:////data/sensable.db`; no `timescale` profile). Both colors mount the same
  `./data/app`. WAL (set on every connect) lets many readers run while one writer writes, but there
  is still exactly one writer. Readings are append-only rows rolled up into `readings_hourly` (keyed
  by `device_id, property, bucket`), so a second ingester also doubles the rollup counts.
* **Migration runs at start.** A second image brought up beside the active one would migrate the
  shared database immediately, before any cutover, which can break the still-serving old color and
  make a return to it unsafe. See [Migrations and rollback](#migrations-and-rollback).

## Shape of the decision

Recorded in [ADR-0032](../adr/0032-blue-green-app-behind-a-controlled-ingress.md).

* **Two colors.** `app-blue` and `app-green`, one shared Compose anchor, differing only by an
  immutable `SENSABLE_COLOR` (`blue` or `green`). At most one runs in steady state.
* **Role from one watched file.** `data/deploy/active_color` holds `blue` or `green`. A container is
  **active** when `SENSABLE_COLOR` equals the file, **standby** otherwise. Each container reads it at
  start and watches it (polling, as `pomerium-render` polls), and moves itself between roles when it
  changes. The file is mounted **read-only** into the app containers and written only by `./sensable`
  on the host, so a compromised app cannot flip roles. A missing, empty or unrecognized value leaves
  every container standby: the safe failure.
* **Active writes; standby does not.** An active container migrates to head, runs ingest and the
  four writers, and serves the whole API. A standby runs none of the writers, holds no MQTT
  connection, does not migrate, and refuses every state-changing API request (any `/api/` request
  whose method is in `UNSAFE`) with `503` and a `Retry-After`. That refusal is checked **before** the
  CSRF check in `SecurityMiddleware`, so a standby rejects a write for being standby, not for a
  missing CSRF header. This is the single-writer guarantee: at most one container writes the database
  or holds the MQTT identity.
* **A promotion rebuilds in-memory state.** Services (`build_services`) are built once at start and
  the live bus is in-process, so a standby's registry, alert state, site settings and retention are
  frozen at its start. On promotion a container rebuilds services from the current database before it
  starts writing, so it never prunes, alerts or ingests off stale state. The lifespan's worker start
  and stop are factored into `start_active`/`stop_active` the role watcher shares.
* **A controlled ingress carries the switch, not Pomerium.** A new `ingress` service (nginx we
  configure) sits between Pomerium and the app on the `edge` network. Pomerium's routes target
  `http://ingress:8000` once (set in `config_text`); after that first rollout no switch changes
  Pomerium. The ingress proxies to the active color; a switch rewrites its upstream file and reloads
  it (`nginx -s reload`, a graceful drain). The auth layer is untouched per switch.

### The cutover is a two-phase handoff {#handoff}

The one file is polled independently by each container, so writing it cannot by itself make the
handoff atomic: for up to one poll the new color could be active before the old one has stopped.
`./sensable cutover` therefore drives the phases in order and waits for each to confirm, rather than
writing the file and walking away:

1. **Demote the old active.** Write `active_color` to the target. The old color's watcher sees it is
   no longer active, stops its writers, closes its MQTT connection, rebuilds a read-only view, and
   begins refusing writes. `./sensable` waits until the old container reports `role: standby` and
   ready. No color ingests or writes during this gap.
2. **Promote the target.** The target's watcher sees it is now active, rebuilds services, migrates to
   head, then starts ingest and the writers. `./sensable` waits until the target reports
   `role: active` and ready.
3. **Switch traffic.** Rewrite the ingress upstream to the target and `nginx -s reload`. Reads move to
   the target; the old worker drains within `worker_shutdown_timeout` (below), so held SSE streams
   reconnect to the target.

Reads are never interrupted: the old color serves reads throughout phases 1 and 2, the target from
phase 3. Writes are refused (`503`, retryable) from phase 1 until phase 3, a few seconds; the web
client retries. Ingest pauses for the same window; sensors re-report. This write pause and ingest gap
are the price of the single-writer guarantee on a shared database, and are stated as such rather than
claimed away.

### The commands

`./sensable standup [color]`: build or pull the `.env` image, create the idle color beside the active
one with `docker compose up -d --no-deps app-<color>` (only that service, so Pomerium, the renderer
and the ingress are untouched). It comes up standby, because `active_color` still names the other
color, so it does **not** migrate. The operator verifies it (health, and real reads through
`docker compose exec`, understanding its live state is a standby snapshot).

`./sensable cutover [color]`: the three phases of [the handoff](#handoff).

`./sensable retire [color]`: stop and remove the now-standby old color. Until then, `cutover` back to
it is the rollback, within the limits in [Migrations and rollback](#migrations-and-rollback).

`./sensable up` brings up the active color named by `active_color` (default `blue`), the ingress, and
the rest of the stack, not both colors. `./sensable down`, `status` and `logs` see both colors.
`./sensable status` shows each color's presence, role, image version, the `active_color`, and the
color the ingress points at.

### The first rollout is a one-time step

Moving an existing deployment onto this feature changes Pomerium's app routes from `http://app:8000`
to `http://ingress:8000` once, which is a single Pomerium config rewrite and a brief blip, done by
`./sensable up` on the upgraded stack. After it, `config_text`'s app target is the constant ingress
host, so a later version bump does not rewrite Pomerium (the indirection is what removes per-deploy
Pomerium churn). `pomerium-render` runs the app image; because its rendered output no longer varies
with the app version, recreating it on a new image does not change Pomerium's config.

## Migrations and rollback {#migrations-and-rollback}

Decision A (owner, 2026-12-09): blue/green supports releases that carry a migration, under a
discipline.

* **Only the active migrates.** A standby does not run `migrate.upgrade`; the active does, at start
  and on promotion. So a standup never migrates the shared database while the other color is live.
* **Migrations are expand-contract (backward-compatible).** A release's migration only adds: new
  tables, nullable or defaulted columns, new indexes. The old color's code keeps working against the
  expanded schema during the overlap, and `cutover` back to it is a real rollback. Destructive or
  renaming ("contract") steps wait for a later release, after the color that needed the old shape is
  retired. This discipline is recorded here, in ADR-0032, and in AGENTS.md.
* **A genuinely breaking release is forward-only.** When a release cannot keep the old color working,
  it is not a blue/green deploy: the operator takes a backup (`./sensable backup`) and recreates in
  place (the current `./sensable up` path, a brief downtime), and `cutover` back is not offered.
* `./sensable standup` reports when the new image's Alembic head is ahead of the database, so the
  operator knows a migration will run at the next cutover; this is informational, not a gate.

## The ingress {#ingress}

* Image: a pinned `nginx` tag, taking the `x-hardening` anchor (`read_only`, `cap_drop: [ALL]`,
  `no-new-privileges`, non-root `user`). nginx therefore writes its pid and temp paths to a `tmpfs`
  (`pid /tmp/nginx.pid;` and `*_temp_path` under `/tmp`); port 8000 is unprivileged, so non-root is
  fine. The `ignored user directive` warning from running non-root is harmless.
* Reload: `./sensable` issues `docker compose exec ingress nginx -s reload` as the container's own
  uid (equivalently `docker kill -s HUP`). `worker_shutdown_timeout` is set to ~30 s so a reload
  closes drained workers' lingering connections; with the app's 15 s SSE keepalive that bounds how
  long a held `/api/v1/events` stream stays on the old color before it reconnects.
* Upstream re-resolution: nginx resolves `proxy_pass` names at load, so the config names the active
  color through a variable with Docker's embedded resolver (`resolver 127.0.0.11 valid=10s;`,
  `set $u app-<color>:8000; proxy_pass http://$u;`). That re-resolves when the active color's
  container is recreated (for example by `up -d` when `data/app.env`'s hash changes) and lets the
  ingress start before the color is in DNS instead of exiting with "host not found".
* SSE and bodies: for `/api/v1/events`, `proxy_buffering off`, `proxy_read_timeout 1h`
  (comfortably over the 15 s keepalive), `proxy_http_version 1.1`, `proxy_set_header Connection "";`.
  `client_max_body_size` is set to match the app's own request limits, since nginx defaults to 1 MB
  while Pomerium/Envoy imposes no such cap today.
* Identity header: the ingress passes `X-Pomerium-Jwt-Assertion` through unchanged and adds no
  `X-Forwarded-*` or `real_ip` trust. The app verifies the JWT signature regardless, so a
  client-forged header fails as it does today.
* The config file lives in a directory bind mount (`./data/ingress` at `/etc/nginx/conf.d`, read-only
  inside), not a single-file mount, because `./sensable` writes it by atomic rename (a new inode) and
  a single-file mount would pin the container to the old inode (the lesson `config-reload.md` records
  for Pomerium).
* The ingress publishes no host port; it is reached only from inside the `edge` network, exactly as
  `app:8000` is today.

## Compose changes and the callers of the `app` service {#callers}

Renaming the `app` service to `app-blue` and `app-green` (one anchor, profiles `blue` and `green`)
touches every current caller of the name. Searched from the repo root; each is updated by this
change:

* `compose.yaml`: `pomerium` `depends_on: app` becomes `depends_on: ingress`; `pomerium-render`
  drops its `depends_on: app` (it polls and tolerates an absent `users.json` already). A new
  `ingress` service is added on `edge`.
* `sensable`: `cmd_setup`'s `dc build app` builds the image through a color service; `up`, `down`,
  `status`, `logs`, `restart` learn the colors (see profiles below).
* `Makefile`: `docker compose build app simulator` builds a color service instead.
* `tests/e2e/run.sh` and `tests/e2e/proxy.sh`: `app` in their `build`, `up -d --wait`, `ps`, `stop`
  lines becomes the default active color (`app-blue`); their `tests/ci` expectations update with them.
* Docs naming the `app` service (`config-reload.md` and others) are updated narratively.

Profiles: `./sensable` passes the needed color profile alongside the operator's own
`COMPOSE_PROFILES` from `.env` (Compose unions them), so `blue`/`green` never clobber `zigbee`, `dev`
or `timescale`. `up` enables the active color; `standup` the idle one too; `status`, `down` and
`logs` enable both so they see both colors.

## In scope

1. `SENSABLE_COLOR` per app container; `data/deploy/active_color` (read-only in the app, written by
   `./sensable`); role derived from them, with missing/invalid leaving every container standby.
2. A runtime role watcher that, without a restart, promotes (rebuild services, migrate, start ingest
   and the four writers) and demotes (stop them, close MQTT, rebuild a read-only view). The lifespan
   is factored into shared `start_active`/`stop_active`.
3. Standby refuses `UNSAFE` `/api/` methods with `503` + `Retry-After`, ahead of the CSRF check;
   `readyz` reports `role`, and its readiness for a standby is the database check alone (not MQTT).
4. `compose.yaml`: `app-blue`/`app-green` from one anchor (profiles `blue`/`green`); a hardened
   `ingress` nginx on `edge` with no host port; the caller updates in [Callers](#callers).
5. `pomerium.py`: the app routes target `http://ingress:8000`.
6. The ingress config in `data/ingress`, generated by setup, meeting [The ingress](#ingress):
   variable upstream + resolver, SSE settings, `worker_shutdown_timeout`, tmpfs pid/temp, identity
   header passed through, `client_max_body_size`.
7. `./sensable` verbs `standup`, `cutover` (the two-phase handoff), `retire`, `status`; `up` starts
   one color; a small `sensable` readiness/role probe `./sensable` can poll via `docker compose exec`.
8. Only the active migrates; the expand-contract rule, documented in the spec, ADR-0032 and AGENTS.md.
9. **Folds #150**: `cmd_setup`, `cmd_check` and `cmd_pair` read `SENSABLE_IMAGE`, `SENSABLE_VERSION`
   and `SENSABLE_MQTT_BASE_TOPIC` from `.env`/`data/app.env`, not the invoking shell.

### Acceptance criteria

Each names a test shape.

1. **Role from file.** Unit: a container whose `SENSABLE_COLOR` equals `active_color` reports active;
   one that differs reports standby; a missing/empty/`"purple"` file reports standby. (test the role
   resolver directly.)
2. **Standby writes nothing.** Unit/integration: with role standby, `transports.connected` is False,
   no writer task is running, and `migrate.upgrade` was not called at start; `GET /api/...` returns
   normally and `POST/PUT/PATCH/DELETE /api/...` returns `503` (ahead of the CSRF 403). (start the app
   standby with a stubbed storage that records whether `upgrade` ran.)
3. **Promotion rebuilds and starts.** Integration: flip `active_color` to a standby container's color;
   within a poll it migrates, `transports.connected` becomes True, the writers run, and its registry
   reflects a device row written to the database after it started (proving a rebuild, not stale
   memory). Flip away: the writers stop and MQTT disconnects.
4. **One writer across the handoff.** Unit on the `cutover` orchestration (fakes for
   `docker compose`): it writes `active_color`, waits for the old to report standby+ready, only then
   treats the target as promotable, waits for target active+ready, and only then reloads the ingress.
   A test that reorders these (promote before demote confirmed) fails. No step connects two active
   colors.
5. **Reads survive, session survives.** e2e (mock IdP): log in, hold a reader, run a cutover; the
   reader sees no failed request beyond the reload drain, and a request after cutover still
   authenticates on the same `_sensable` cookie.
6. **SSE reconnects to the new color.** e2e: hold an `/api/v1/events` stream across a cutover; it
   reconnects and resumes receiving live data within `worker_shutdown_timeout`. (Falsified if it stays
   pinned to the old color receiving only keepalives.)
7. **Ingress posture.** Config/compose assertions (tests/ci): the `ingress` service publishes no host
   port; its config carries the SSE directives, the variable upstream + resolver, and
   `worker_shutdown_timeout`; it forwards `X-Pomerium-Jwt-Assertion` unchanged and adds no
   `X-Forwarded-*`/`real_ip` trust.
8. **Commands.** tests/ci (fakes of `docker`/`compose`): `standup` creates only the idle color and
   runs no migration; `up` starts one color with the operator's profiles preserved; `status`/`down`
   see both; `cutover` follows criterion 4; `retire` removes the idle color.
9. **Migrations.** A standup against an image whose Alembic head is ahead of the database does not
   migrate until cutover; `standup` reports the pending migration. (unit on the standup path with a
   fake Alembic head.)
10. **#150.** `setup`/`check`/`pair` use the `.env` values for image, version and base topic. (tests
    that set them only in a fake `.env` and assert the commands use them.)

## Out of scope

* No change to Pomerium's auth, routes policy, IdP or TLS; only the upstream host the app routes
  target, and only at the one-time first rollout.
* No multi-writer storage. This guarantees one writer; it does not make SQLite take two. The standby
  refusal holds on the `timescale` profile too (correct there, though Postgres would tolerate more).
* No automatic health-based failover or rollback, and no promotion when the active color crashes:
  `cutover` is operator-run. (A crashed active leaves the ingress on a dead upstream until the
  operator acts; recovering it is a manual `cutover`/`up`.)
* No zero-loss ingest and no zero write-downtime: a few-seconds ingest gap and write-`503` window at
  cutover are accepted (reads are not interrupted).
* No blue/green for Mosquitto, Zigbee2MQTT, the simulator, Pomerium or Timescale. Only the app.
* No contract (destructive) migrations in a blue/green release; they wait for a later release.

## Deferred

* Asset and API skew during a switch: a browser holding the old PWA's hashed assets or an old service
  worker precache list may request paths the new image no longer serves until it reloads. File as an
  issue if it bites; the service worker and hashed assets make it self-healing on reload in the common
  case.

## Assumptions

* The web PWA ships inside the app image (AGENTS.md: the `Dockerfile` also builds `web/`), so app
  blue/green covers the web; no separate web service. `EventSource` reconnect on a drained stream is
  acceptable and is not a lost session.
* The role poll interval is ~1 s (the order of `pomerium-render`'s 2 s poll); the exact value is an
  implementation detail, not a criterion, except that criteria 3 and 6 are met "within a poll" /
  "within `worker_shutdown_timeout`".
* `active_color` defaults to `blue`; `sensable setup` creates `data/deploy/active_color` if absent.
* The ingress listens on `:8000`, so the only change in `config_text` is the host name.
* Under `lan-only` (no Pomerium), `LanOnlyVerifier` sees the ingress as the client peer, an in-range
  address, the same effect the proxy has today; the lan-only topology is otherwise unchanged.
* Two app containers open the same SQLite file under WAL with `busy_timeout=5000`, one writing while
  the other reads; the write pause in the handoff means they are never both writing.

## Threat model

The ingress is a new hop for data that already crossed Pomerium, not a new input source: end-user
HTTP reaches it only through Pomerium on the authenticated path, and the app still verifies the JWT
signature, so a client-forged `X-Pomerium-Jwt-Assertion` fails as today. Its exposure equals the
`app` service's today: the `edge` network also holds `zigbee2mqtt` (a third-party image) and
`cloudflared`, any of which can reach `ingress:8000` as they can reach `app:8000` now; this is
preserved, not introduced. What the ingress adds that needs refusing, each an acceptance criterion
(7) with a test:

* **No host-published port** on the ingress, so it is never reachable from off the Docker networks.
* **No client-controlled upstream.** The upstream is `app-blue`/`app-green` by the server-written
  config alone; no request header or path selects it.
* **The identity header is passed through unchanged**, and no `X-Forwarded-*` or `real_ip` trust is
  added that could let a client spoof a source address to `LanOnlyVerifier`.

CI already runs the stack's dependency and secret scanning (gitleaks in pre-commit and the local
suite; `pip-audit --skip-editable` in the suite), so this change adds no scanning gap.
