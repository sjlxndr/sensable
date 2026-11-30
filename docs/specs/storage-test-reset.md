# Spec: storage tests on TimescaleDB only, reset by truncation

Status: implemented (PR #101). Amends [ADR-0004](../adr/0004-pluggable-storage-sqlite-postgres-timescale.md)
(Consequences) and [ADR-0019](../adr/0019-local-suite-attested-before-merge.md) (In scope
items 6 and 7).

## Audience

The owner, who checks the behavior against what was asked and decides whether what plain
PostgreSQL loses is acceptable, and whoever writes the tests and code, who takes the acceptance
criteria from here. Contributors land here from AGENTS.md's Traps, which will link this spec, to
learn which storage tests need an empty schema and how to mark them.

Where the stated constraints pull against each other:

- **ADR-0004 says the storage tests run on SQLite, PostgreSQL and TimescaleDB; the owner asked
  for TimescaleDB only.** The owner's word supersedes ADR-0004's consequence. What plain
  PostgreSQL loses is listed under Consequences, so the trade is made in the open.
- **A test is independent of the ones before it vs. not rebuilding the schema for each test.**
  A truncated database differs from a fresh one only in what truncation leaves standing: the
  schema, `alembic_version`, TimescaleDB's hypertable and compression settings. All of those
  are what a fresh migration to the latest revision would build, so a test at the latest
  revision cannot tell them apart. A test that migrates for itself can, so it keeps today's
  reset. Such a test can leave the schema at an older revision; the next test's truncation
  empties those tables, and the app's startup migrates them to the latest revision, as it would
  on an empty schema.

## Context

`.github/local-suite` runs seven storage test files twice, on `postgres:17` and on
`timescale/timescaledb:2.32.1-pg17`. Measured on the owner's host on 2026-11-29: about 129s for
the PostgreSQL run and 316s for the TimescaleDB run (284 tests).

With `ZBUI_TEST_DATABASE_URL` set, the `settings` fixture in `app/tests/conftest.py` calls
`_reset_postgres`, which drops and recreates the `public` schema before every test, and the
app's startup then runs every migration again. On TimescaleDB, a drop takes about 0.43s and the
migrations from empty about 0.52s. Truncating every table takes about 0.24s, and the startup
migration then finds the schema already at the latest revision and takes about 0.08s. That is
about 0.63s saved for each test that starts the app; with all but the four below doing so,
about 175s at most.

Four tests run migrations themselves from an empty schema:
`test_migration_0007_keeps_settings_and_drops_the_other_kind` in `app/tests/test_panels.py`, and
`test_backfill_and_downgrade`, `test_backfill_without_watermark_inserts_no_rollups` and
`test_backfill_crosses_batches` in `app/tests/test_derived_backfill.py`.

## In scope

1. `.github/local-suite` runs the storage tests on `timescale/timescaledb:2.32.1-pg17` only,
   the image `compose.yaml` ships. The loop over two images goes. The new
   `tests/test_storage_reset.py` (Acceptance) joins the list of storage test files there and
   in AGENTS.md.
2. With `ZBUI_TEST_DATABASE_URL` set, the `settings` fixture resets the database before each
   test by truncation: it stops this database's TimescaleDB background workers when the
   extension is installed, as today, then truncates every table in `public` except
   `alembic_version`, restarting identities, in one `TRUNCATE ... RESTART IDENTITY`. The schema
   has no foreign keys, so no `CASCADE` is needed. When `public` holds no such table, it
   truncates nothing.
3. A test marked `@pytest.mark.empty_schema` gets today's reset instead: `public` dropped and
   recreated. The four tests listed under Context carry the marker. The marker is registered
   in `app/pyproject.toml`'s `[tool.pytest.ini_options]`. Without `ZBUI_TEST_DATABASE_URL` the
   marker changes nothing, since every SQLite test already gets a new file.
4. Docs follow:
   - ADR-0004's Consequences say the storage tests run on SQLite and TimescaleDB, with a note
     that this spec superseded the PostgreSQL run.
   - ADR-0019 In scope item 6 names one image, and item 7 speaks of one Postgres container.
   - `docs/architecture.md`'s storage section: the suite runs the storage tests on SQLite and
     TimescaleDB, not "all three".
   - The CHANGELOG's Unreleased line "Every check runs locally (ADR-0019)" stops naming
     PostgreSQL, and a new line under Unreleased says what changed.
   - AGENTS.md: Known tensions, the "Storage, ingest or alerts" row, and the "Storage tests on
     PostgreSQL and TimescaleDB" section (its heading, which becomes "Storage tests on
     TimescaleDB", with the Known tensions link to its anchor; its text; and the `postgres:17`
     swap-in line). In Traps, the "TimescaleDB test reset" bullet says the workers are stopped
     before either reset, and the bullet on a failure that reproduces on only one storage leg
     speaks of a failure only on TimescaleDB. Traps gains the marker, linking this spec: a
     test that migrates for itself needs `empty_schema`.
   - The docstring of `app/tests/test_derived_backfill.py`, the comment on the `settings`
     fixture, the comment in `_reset_postgres` on the lock the `DROP` waits on, and the comment
     above the storage run in `.github/local-suite`.
   - ADR-0017 and the specs already implemented quote the old section name and the PostgreSQL
     run; they record what was true then and are left as written.

### Acceptance

`app/tests/test_storage_reset.py` holds these, run with `ZBUI_TEST_DATABASE_URL` set and
skipped on SQLite, since the reset they test is PostgreSQL's:

- The truncating reset, called directly after a migration to the latest revision and rows
  written to `devices`, `readings` (on TimescaleDB, in a compressed chunk too) and `messages`,
  leaves every table in `public` but `alembic_version` empty, `alembic_version` naming the
  latest revision, and a new `messages` row's `id` at 1.
- A sequence of tests in `app/tests/storage_reset_sequence.py`, a name `pytest`'s default
  `test_*.py` pattern does not collect, run by a test in `test_storage_reset.py` as a pytest
  subprocess from `app/` over that file alone, with `ZBUI_TEST_DATABASE_URL` passed through.
  The file sits beside `conftest.py`, so its fixtures apply, and a session over one file runs
  its tests in the file's order:
  1. an unmarked test writes a `messages` row through the app;
  2. an unmarked test, before starting the app, finds `alembic_version` naming the latest
     revision and `messages` standing and empty, so the fixture truncated rather than dropped;
  3. a test marked `empty_schema` finds no table in `public`, so the marker was honored, then
     migrates to revision `0004` and stops there;
  4. an unmarked test then starts the app, which migrates to the latest revision: afterwards
     `alembic_version` names it, `panels` (absent at `0004`) exists, and every table is empty.

  The outer test asserts the session reported four passed and none skipped or failed. It fails
  with the marker ignored (step 3) or with the fixture still dropping the schema (step 2).

Beyond the file:

- Every storage test passes on `timescale/timescaledb:2.32.1-pg17` with the new reset in three
  runs in a row, since issue #9's deadlock showed in 8 runs of 10. Each run's time is recorded
  in the PR; no time is a pass mark.
- `.github/local-suite` passes in a fresh clone of this branch's head on the owner's host,
  through `merge-queue --attest-only`.

## Out of scope

- Other slow tests: `test_backfill_crosses_batches` (about 20s) and
  `test_id_suffix_fits_at_the_cap` (about 7s on TimescaleDB).
- `make lint test` running `npm run check` twice.
- Making `make e2e` reuse an existing image (#94).
- The SQLite reset, which already creates a new file per test.
- Removing plain-PostgreSQL support from the app: only the test run goes.

## Deferred

None.

## Assumptions

- Truncation leaves TimescaleDB's hypertable, its compression settings and its compression
  policy in place, as a fresh migration would build them. Compressed chunks go with the rows.
- The background workers are stopped before every reset. Today each test's migration
  recreates the extension and so restarts them; after this change only an `empty_schema`
  test's does, so they stay stopped through runs of unmarked tests. No storage test relies on
  a policy job running (none calls `run_job` or adds a policy); the backfill tests compress
  chunks themselves.
- A test that migrates for itself but lacks the marker starts at the latest revision, where
  Alembic treats an upgrade to an older revision as a no-op (checked on SQLite with
  `command.upgrade(cfg, "0004")` after `head`). The migration it tests never runs, so it fails
  on the TimescaleDB run, though not with a message naming the marker. AGENTS.md's Traps says
  so; no guard is added.
- The marker is named `empty_schema`.

## Consequences

- The local suite gives up testing on PostgreSQL without the TimescaleDB extension: the branch
  of migration `0002` that skips TimescaleDB, and `readings` as a plain table rather than a
  hypertable. SQLite still covers a backend without TimescaleDB, though not PostgreSQL's
  dialect. `readings` has no unique index or primary key, and outside the migrations
  `app/src` calls no TimescaleDB function, so a query that works on the hypertable is expected
  to work on the plain table; an operator running plain PostgreSQL is the first to find out if
  it does not.
- A full local-suite run is expected to lose about 129s from the PostgreSQL run and up to
  about 175s from the TimescaleDB run.
