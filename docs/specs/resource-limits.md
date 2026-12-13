<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: memory limits, a clean stop, and an honest Raspberry Pi claim

Status: draft

Issue: [#256](https://github.com/sjlxndr/sensable/issues/256).

## Requirement

The owner decided (2026-12-13) that for v0.1.0 the README calls a Raspberry Pi "should work,
untested" rather than supported, and the arm64 test becomes an issue of its own. The rest of the
issue stands: conservative memory limits, Postgres memory tuned to its limit, and a stop that
gives the app time to finish its demotion.

## Current behavior

- `README.md`'s Requirements list "x86-64 or Raspberry Pi 4/5, 64-bit" as hosts. Nothing builds
  or tests arm64 (ADR-0019: "An arm64 build, including the Raspberry Pi hosts `README.md` lists,
  is not tested before a merge").
- No service in `compose.yaml` has a memory limit, so one runaway container can take the whole
  host and the kernel's OOM killer picks its victim from everything on it.
- The `timescale` service tunes Postgres only once, when it creates the database: the image's
  `/docker-entrypoint-initdb.d/001_timescaledb_tune.sh` runs `timescaledb-tune` against the
  container's cgroup memory limit, or the host's whole memory when there is none. With no limit,
  `shared_buffers` is a quarter of the host's memory and `effective_cache_size` three quarters,
  written into `postgresql.conf` in the data directory, where they stay. Migration 0018
  (`_decompress_readings`) decompresses every compressed chunk of `readings` in one go.
- The app sets no `stop_grace_period`, so Docker sends SIGKILL 10 s after SIGTERM.
- On SIGTERM, uvicorn stops accepting connections and then waits, with no time limit, for every
  open connection to finish before it runs the lifespan shutdown (`lifespan` in
  `app/src/sensable/api/app.py`), whose `_demote` stops the workers, drains in-flight requests
  for up to `drain_grace_seconds` (10 s) and closes storage. An `/api/v1/events` stream ends only
  when the bus closes, the user is removed or the client goes, and `Bus.close` is called only by
  `_demote`. So while any browser has the app open, the wait never ends: measured on this branch's
  base, `sensable serve` with one open event stream was still running 30 s after SIGTERM, having
  logged only "Waiting for connections to close". Under Docker every stop of an app color with a
  browser open is a SIGKILL after 10 s, and the teardown never runs. A longer grace period alone
  would only delay the kill.
- `./sensable`'s cutover hard-stops a color that will not report parked (`hard_stop`, `dc stop`),
  which relies on the stop ending the process.

## Design

### A clean stop

- `sensable serve` runs uvicorn through a `uvicorn.Server` subclass whose `shutdown` first closes
  the active services' bus (`app.state.svc.bus.close()`, when the app has services), then runs
  uvicorn's own shutdown. Every event stream then ends at once, as on a demotion, and uvicorn's
  wait for open connections ends with them.
- The server is configured with `timeout_graceful_shutdown`, a constant `SHUTDOWN_GRACE` of 5 s in
  `app/src/sensable/__main__.py`. A request that is still running after it, such as one holding a
  demotion in `stopping`, is cancelled, and the lifespan shutdown runs; with `draining` set it
  closes storage at once. This is the backstop; in the ordinary case nothing is cancelled and
  nothing is logged at error level.
- Each app color's `stop_grace_period` is 30 s: `SHUTDOWN_GRACE` plus `drain_grace_seconds` plus
  margin for the teardown on a slow host.
- The `timescale` service's `stop_grace_period` is 60 s. Its image stops Postgres with SIGINT, a
  fast shutdown that writes a checkpoint first; on an SD card a checkpoint of up to
  `shared_buffers` can take tens of seconds, and a SIGKILL during it means crash recovery on the
  next start.

### Memory limits

Every service in `compose.yaml` gets a `mem_limit`. A limit is a ceiling, not a reservation: it
makes the kernel kill the container that exceeded it, which its restart policy then brings back, rather than something else on the host. The values leave room above what each service used
on the owner's x86-64 host (96 CPUs, `docker stats`, 2026-12-13), since several of these
programs size themselves by CPU count:

| Service | `mem_limit` | Observed |
|---|---|---|
| `mosquitto` | 128m | 5 MiB |
| `zigbee2mqtt` | 512m | 97 MiB |
| `app-blue`, `app-green` | 768m | 145 MiB |
| `ingress` | 256m | 76 MiB |
| `pomerium-render` | 256m | not running there |
| `pomerium` | 1g | 408 MiB |
| `cloudflared` | 256m | not running there |
| `simulator` | 256m | not running there |
| `timescale` | 1g | not running there |

The limits live in `compose.yaml`, not in a Pi overlay, so any small host gets them. An operator
who needs more raises one in a Compose override file. `compose.yaml`'s header says so, and that a
`COMPOSE_FILE` set in `.env` must list the override too.

### Postgres memory

The `timescale` service passes its memory settings on Postgres's command line (`command:
["postgres", "-c", ...]`), which takes precedence over `postgresql.conf`, so they hold for a data
directory tuned on any earlier host as for a new one. The values are what `timescaledb-tune`
picks for 1 GB and 4 CPUs:

- `shared_buffers=256MB`
- `effective_cache_size=768MB`
- `work_mem=8MB`
- `maintenance_work_mem=128MB`

`max_connections=100` is passed as well. `timescaledb-tune` lowers it to 25 for 1 GB, which a new
database created under the limit would otherwise get, and two app colors' default pools (5
connections plus 10 overflow each) can need 30.

### The README

The Requirements bullet names x86-64 hosts as supported and says a 64-bit Raspberry Pi 4 or 5
should work but is untested. The arm64 test is
[#294](https://github.com/sjlxndr/sensable/issues/294).

## In scope (acceptance criteria)

1. Sent SIGTERM while a client holds `/api/v1/events` open, `sensable serve` exits within 10 s,
   logs "Sensable parked" first, and logs nothing at error level. A test runs the real command
   as a subprocess.
2. `sensable serve`'s server is configured with `timeout_graceful_shutdown` equal to
   `SHUTDOWN_GRACE`, 5 s. A test builds the server the command builds and reads its config.
3. `docker compose config` gives both app colors a `stop_grace_period` of at least
   `SHUTDOWN_GRACE` plus `Settings().drain_grace_seconds` plus 5 s, and `timescale` 60 s.
4. `docker compose config`, with every profile enabled, gives every service a `mem_limit`, with
   the values in the table above.
5. A TimescaleDB container started with the `timescale` service's command and memory limit
   reports `shared_buffers` 256MB, `effective_cache_size` 768MB, `work_mem` 8MB,
   `maintenance_work_mem` 128MB and `max_connections` 100, both for a new data directory and for
   one created on a host tuned for 64 GB. A test runs it on real Docker.
6. The README's Requirements call a Raspberry Pi untested, and `compose.yaml`'s header says how
   to raise a limit.
7. `make e2e` passes with the limits in place.

## Out of scope

- An arm64 build or test, and prebuilt multi-arch images ([#279](https://github.com/sjlxndr/sensable/issues/279)).
- CPU limits (`cpus`). CPU contention slows a host down but does not crash it, and a cap would
  only slow the image build, the first start and migration 0018.
- The number of nginx and Envoy workers, which follow the CPU count. On a Pi that is 4.
- `drain_grace_seconds` and the cutover's own timeouts, which stay as they are.

## Deferred

- Building and running the stack on a Raspberry Pi:
  [#294](https://github.com/sjlxndr/sensable/issues/294).

## Assumptions

- The owner's deployment (SQLite, no `timescale`) runs with these limits too; each sits at least
  2.5 times above what that service used there.
- The ordinary stop logs nothing at error level; a request cancelled by the backstop may log a
  traceback, which is acceptable for a request that would otherwise have been killed.
- `./sensable`'s cutover `hard_stop` now takes up to `SHUTDOWN_GRACE` plus the teardown to end a
  color holding a demotion in `stopping`, rather than Docker's 10 s SIGKILL.
