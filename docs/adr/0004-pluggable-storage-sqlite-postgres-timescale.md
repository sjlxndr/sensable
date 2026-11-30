---
status: accepted
date: 2026-11-26
---

# Pluggable storage: SQLite default, Postgres/TimescaleDB supported

## Context and Problem Statement

Readings, alert state, users and push subscriptions need storage. Small installs want zero-ops; larger installs may want Postgres or TimescaleDB.

## Considered Options

* SQLite only
* Postgres only
* TimescaleDB only
* Storage interface with SQLite and Postgres/Timescale backends

## Decision Outcome

Chosen option: "Storage interface with SQLite (default) and Postgres backends; Timescale features auto-detected on Postgres". SQLite (WAL) is enough for typical installs. A repository layer keeps the rest of the app backend-agnostic. On Postgres with the Timescale extension, readings become a compressed hypertable.

### Consequences

* Dialect-aware migrations (Alembic).
* The local suite runs the storage tests against SQLite and TimescaleDB. Plain PostgreSQL
  stopped being tested in [storage-test-reset.md](../specs/storage-test-reset.md), which says
  what that gives up; it remains a supported backend.

### Implementation note (2026-11-26)

Hourly rollups use one portable job (`readings_hourly` table, filled for completed hours) on all
backends, rather than Timescale continuous aggregates. One code path is simpler to test, and the
rollup volume is small. On TimescaleDB, migration `0002` adds the hypertable (7-day chunks) and a
compression policy (chunks older than 14 days, segmented by device and property). Verified against
`timescale/timescaledb:2.32.1-pg17`. Continuous aggregates can replace the job later if anyone
needs them.
