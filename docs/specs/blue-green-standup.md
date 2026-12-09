<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: blue/green standup, switch cleanly without losing the session

Status: draft

## Requirement

The owner, 2026-12-09: "build a blue/green standup process so that I switch cleanly between old
and new containers and don't lose my session. will need coordination with the web service and/or
pomerium", amended the same session: "We might not need to mess with pomerium if we put an nginx
container we control in front."

Deploy a new app image beside the running one, verify it taking real reads, switch to it with no
visible outage, and retire the old one, without logging the operator out and without a second
instance corrupting the data while both are up.

## Audience

Whoever implements or reviews this change, and later whoever operates an upgrade or changes the
stack's front edge. It says what "active" and "standby" mean for an app container, how exactly one
container writes at a time, how traffic moves between colors, and which `./sensable` commands drive
the sequence. It assumes [config-reload.md](config-reload.md) (how a changed file reaches a running
container), [ADR-0005](../adr/0005-auth-pomerium-pluggable-idp.md) (the app verifies identity, it
does not hold a session) and [ADR-0025](../adr/0025-pomerium-config-rendered-by-its-own-container.md)
(Pomerium's config is rendered, not hand-edited).

## Why the session is not at risk, and what actually is

The app holds no session. It runs no login flow: every request carries
`X-Pomerium-Jwt-Assertion`, which `JwtHeaderVerifier` (`app/src/sensable/auth/__init__.py`) checks
against the issuer's JWKS. The session lives entirely in Pomerium (the `_sensable` cookie set in
`config_text`, `app/src/sensable/pomerium.py`). So swapping the app container cannot log the
operator out, as long as Pomerium itself is not swapped and its config is not rewritten out from
under it. This spec never restarts Pomerium and never rewrites Pomerium's config during a switch.

What is at risk is the data, because an app container is not only a web server. It also runs the
MQTT ingest and four background writers, started in the lifespan of `create_app`
(`app/src/sensable/api/app.py`): `s.transports.tasks()` (ingest), `alerts.run`, `_maintenance`
(rollup and prune), `remote.run` and `automations.run`. Two consequences force a single writer:

* **One MQTT identity.** Each connection uses `identifier=f"sensable-{self.kind}"`
  (`app/src/sensable/connections.py`), fixed, not per container. Two ingesting containers connect
  with the same client id, so the broker evicts one when the other connects; left both ingesting,
  they flap, each reconnect kicking the other.
* **One SQLite writer.** This deployment stores to SQLite (`database_url` default
  `sqlite+aiosqlite:////data/sensable.db`; no `timescale` profile). Both colors mount the same
  `./data/app`, and SQLite takes one writer at a time. Readings are append-only rows rolled up into
  `readings_hourly` (keyed by `device_id, property, bucket`), so a second ingester also doubles the
  rollup counts.

## Decision

Carried by an ADR (blue/green behind a controlled ingress). The shape:

* **Two colors.** `app-blue` and `app-green`, identical but for an immutable `SENSABLE_COLOR`
  (`blue` or `green`) in each one's environment. At most one is running in steady state; a standup
  brings the idle color up beside the active one.
* **Role derives from one watched file.** `data/app/active_color` holds `blue` or `green`. A
  container is **active** when `SENSABLE_COLOR` equals the file's contents, **standby** otherwise.
  Each container reads the file at start and watches it (polling, as `pomerium-render` polls), and
  moves itself between roles when the file changes. There is no separate standby flag: the file is
  the single source of truth, and writing it is the one act that promotes and demotes.
* **Active runs everything; standby writes nothing.** An active container runs ingest and the four
  background writers and serves the whole API. A standby container serves reads, runs none of the
  writers, holds no MQTT connection, and refuses every state-changing API request (any `/api/`
  request whose method is in `UNSAFE`) with `503`. That is the guarantee that at most one container
  writes the database or the broker, which SQLite and the fixed MQTT id require.
* **A controlled ingress carries the switch, not Pomerium.** A new `ingress` service (nginx we
  configure) sits between Pomerium and the app. Pomerium's routes target `http://ingress:8000`
  once, set in `config_text`, and never change again per deploy. The ingress proxies to the active
  color's service; switching colors rewrites its upstream and reloads it (`nginx -s reload`, a
  graceful drain of in-flight requests). The auth layer is untouched by a switch, so a botched
  switch cannot affect the session.

### The sequence

`./sensable standup [color]`: build or pull the current `.env` image, create the idle color
beside the active one. It comes up standby on its own, because `active_color` still names the other
color. The operator verifies it (health, and real reads through a side request to its service).

`./sensable cutover [color]`: (1) write `active_color` with the target color; the target's watcher
promotes it to active and the old active's watcher demotes it to standby, within one poll; (2) wait
until the target reports `role: active` and ready; (3) rewrite the ingress upstream to the target
and `nginx -s reload`. After step 1 and before step 3, traffic still reaches the old color, which
now serves reads and `503`s writes, while the target is the sole writer. The ingest gap is one poll
interval; readings resume on the next sensor report.

`./sensable retire [color]`: stop and remove the now-standby old color. Until then, `cutover` back
to it is the rollback.

`./sensable up` starts the active color named by `active_color` (default `blue`), the ingress, and
the rest of the stack, not both colors. `./sensable status` shows each color's presence, role,
image version, the `active_color`, and which color the ingress points at.

## In scope

1. `SENSABLE_COLOR` on each app container and the `active_color` file; role derived from them.
2. A runtime role watcher in the app that starts the writers and ingest on promotion and stops them
   on demotion, without a restart. The lifespan's worker start/stop is factored so the watcher and
   the lifespan share it.
3. Standby refuses `UNSAFE` `/api/` methods with `503`; `readyz` (and `healthz`) report the role.
4. `compose.yaml`: `app-blue` and `app-green` (profiles `blue`/`green`) from one anchor; a new
   `ingress` nginx service on the `edge` network, not published to any host port; `pomerium-render`
   no longer ordered behind `app`.
5. `pomerium.py`: every app route targets `http://ingress:8000` instead of `http://app:8000`.
6. The ingress config, generated by setup from the stack's inputs, proxying to the active color,
   SSE-aware for `/api/v1/events` (`proxy_buffering off`, `proxy_read_timeout 0`), passing
   `X-Pomerium-Jwt-Assertion` through unchanged.
7. `./sensable` verbs `standup`, `cutover`, `retire`, and `status` extended; `up` starts one color.
8. **Folds #150**: `cmd_setup`, `cmd_check` and `cmd_pair` read `SENSABLE_IMAGE`,
   `SENSABLE_VERSION` and `SENSABLE_MQTT_BASE_TOPIC` from the same place Compose and setup do
   (`.env` / `data/app.env`), not the invoking shell, so a standup tags and runs the same image.

### Acceptance criteria

* A container whose `SENSABLE_COLOR` matches `active_color` starts active (ingest and all four
  writers running); one that does not starts standby (none running, no MQTT connection).
* Writing the other color into `active_color` moves a running active container to standby and a
  running standby container to active, with no restart, within one poll interval.
* A standby container answers `GET /api/...` normally and answers `POST/PUT/PATCH/DELETE /api/...`
  with `503`; `readyz` reports the current role.
* With both colors up, the database and the broker have exactly one writer at every instant: the
  active color. (Shown by a standby refusing writes and holding no MQTT connection.)
* Pomerium's rendered `config.yaml` targets the ingress, and no `./sensable` switch rewrites it.
* `cutover` changes the served color with no failed request for an already-connected reader beyond
  the graceful-reload drain, and the operator's session (the `_sensable` cookie) still
  authenticates afterward.
* `./sensable setup`/`check`/`pair` use the `.env` values for image, version and base topic
  (#150).

## Out of scope

* **No change to Pomerium's auth, routes policy, IdP or TLS.** Only the upstream host the app
  routes target changes, once.
* **No multi-writer storage.** This does not make SQLite take two writers; it guarantees one. On
  the `timescale` profile the single-writer refusal is still enforced (it is correct there too,
  though Postgres would tolerate more); this spec does not relax it for Postgres.
* **No automatic health-based failover or rollback.** `cutover` is operator-run; there is no
  watchdog that switches colors on its own.
* **No zero-loss ingest.** A one-poll ingest gap at cutover is accepted; sensors re-report.
* **No blue/green for Mosquitto, Zigbee2MQTT, the simulator, Pomerium or Timescale.** Only the app.
* **No host-published ingress port.** The ingress is reachable only from Pomerium on the `edge`
  network. `SENSABLE_TLS=proxy`/`tunnel` keep terminating in front of Pomerium as today.

## Deferred

* (none yet)

## Assumptions

* The web PWA is served by the app image itself (AGENTS.md: the app `Dockerfile` also builds
  `web/`), so blue/green of the app covers the web with no separate web service. The browser's
  live stream (`/api/v1/events`, `EventSource`) reconnects on its own when the ingress drains the
  old upstream; a reconnect is acceptable and is not a lost session.
* The role poll interval is ~1 s, matching the order of `pomerium-render`'s 2 s poll; the exact
  value is an implementation detail recorded here, not a criterion.
* `active_color` defaults to `blue`; `sensable setup` creates it if absent.
* The ingress listens on `:8000` so the only change in `config_text` is the host name.

## Security notes (why no Threat model section)

This change adds no new externally controlled input, so it carries no Threat model section (the
ladder requires one only when data crossing a trust boundary changes). The ingress sits behind
Pomerium on an internal Docker network and is not published to any host port, so nothing reaches it
unauthenticated. `active_color` and the ingress config are written by setup and `./sensable`, the
owner's own shell, which the ladder's boundary definition excludes. Two properties are preserved
rather than introduced: the ingress passes `X-Pomerium-Jwt-Assertion` through unchanged (the app
still verifies its signature, so a client-forged header fails as before), and a standby container
refuses writes, so exposing a second instance cannot be used to write around the active one.
