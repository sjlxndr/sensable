# Spec: prune in batches

Status: proposed

Issue: [#172](https://github.com/sjlxndr/sensable/issues/172), deferred by
[units-retention.md](units-retention.md).

## Problem

`Storage.prune` (`app/src/sensable/storage/repo.py`) runs every 10 minutes from `maintain_once`
in `app/src/sensable/api/app.py`. It deletes every raw message older than the raw-messages period
and every reading before the readings cutoff in one transaction. In steady state that is 10
minutes of rows. After an admin shortens retention on **Settings** (for example from 365 days to
2), the next pass deletes most of a year at once:

- **SQLite:** the delete holds the database's one write lock until it commits. Ingest's writes
  wait on `PRAGMA busy_timeout=5000` (`Storage.open`) and fail with "database is locked" once the
  delete runs past 5 seconds.
- **TimescaleDB:** `readings` is a hypertable in 7-day chunks, compressed after 14 days
  (`0002_timescale`). A `DELETE` over compressed chunks decompresses them inside one long
  transaction, which needs disk for the decompressed rows while it runs.

## Current behavior

1. `prune(raw_messages, readings_keep, now)` deletes `messages` with `ts < now - raw_messages`,
   then `readings` with `ts < cutoff`, in one `engine.begin()` transaction.
2. `_readings_cutoff` is `min(now - readings_keep, rollup watermark)`, or no cutoff (no readings
   deleted) before the first rollup.
3. `prune_counts` counts the same rows without deleting; `test_the_impact_counts_what_prune_would_delete`
   in `app/tests/test_units_retention.py` checks the two agree.
4. `messages` has an integer primary key `id`; `readings` has none (so TimescaleDB can partition
   it), which on SQLite leaves its implicit `rowid`.

## In scope

Acceptance criteria:

1. **Same rows deleted.** A pass deletes exactly what it deletes today: messages before
   `now - raw_messages`, readings before the readings cutoff (`_readings_cutoff`, unchanged), and
   nothing at or after either. `prune_counts` is unchanged and still agrees with it.
2. **Messages in batches, on every backend.** Old messages are deleted oldest `id` first, at most
   `PRUNE_BATCH` rows per transaction, each batch committed before the next starts, until none
   remain before the cutoff.
3. **Readings in batches on SQLite.** The same, by `rowid`.
4. **Readings by whole chunks on TimescaleDB.** `drop_chunks('readings', older_than => cutoff)`
   removes every chunk wholly before the cutoff, compressed or not, without decompressing it.
   The rows left before the cutoff, all in the one chunk that spans it, go in one `DELETE`.
5. **A failed batch keeps the earlier ones.** A pass that fails partway leaves the batches it
   committed deleted, raises as today (`_maintenance` logs it), and the next pass carries on
   from what is left.

Tests, in `app/tests/test_units_retention.py` (already in the TimescaleDB list):

- With `PRUNE_BATCH` set to 2 and more old rows than that in both tables, a pass deletes every
  old row and keeps every newer one, and no transaction deletes more than 2 messages, nor, on
  SQLite, more than 2 readings. Transactions and their deleted row counts are read from the
  engine's `after_cursor_execute` and `commit` events. (1, 2, 3)
- On TimescaleDB, with readings in several compressed chunks and a cutoff inside a later one,
  a pass leaves no chunk wholly before the cutoff in `timescaledb_information.chunks` (a
  `DELETE` empties chunks but leaves them listed), no reading before the cutoff, and every
  reading after it. (1, 4)
- A pass whose second message batch fails (an `before_cursor_execute` listener raising on the
  second `DELETE`) raises, and the first batch's rows stay deleted. (5)

## Out of scope

- Plain PostgreSQL without TimescaleDB: its readings keep today's single `DELETE`. It is not
  tested ([ADR-0004](../adr/0004-pluggable-storage-sqlite-postgres-timescale.md)), and batching
  a table with no key there needs `ctid`, which nothing would exercise.
- `readings_hourly`: never pruned, unchanged.
- An index on `readings.ts` for SQLite. The `rowid` batches walk the table in insertion order,
  which is close to time order, and stop after `PRUNE_BATCH` matches.
- Pruning at once when retention is saved; the next maintenance pass still does it.

## Deferred

None.

## Assumptions

- `PRUNE_BATCH` is 10,000 rows: a few tens of milliseconds of SQLite writes, far under the
  5-second busy timeout, and few enough commits that a year of rows takes seconds, not minutes.
- Messages and readings are no longer deleted in one transaction together. Nothing reads them as
  a pair, and a partial pass is finished by the next one.
- The readings cutoff is computed once per pass, before the first batch: the watermark only moves
  forward, so a cutoff read later would be the same or later.
- On TimescaleDB the single `DELETE` after `drop_chunks` is bounded by one 7-day chunk, which is
  what a pass deletes there today after a shortening of under 7 days.
