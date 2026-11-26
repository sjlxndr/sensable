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

Chosen option: "Storage interface with SQLite (default) and Postgres backends; Timescale features auto-detected on Postgres". SQLite (WAL) is enough for typical installs. A repository layer keeps the rest of the app backend-agnostic. On Postgres with the Timescale extension, readings use a hypertable, rollups use continuous aggregates, and old data is compressed.

### Consequences

* Dialect-aware migrations (Alembic).
* CI runs the storage test suite against SQLite, Postgres and TimescaleDB.
