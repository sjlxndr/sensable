# Spec: a short window past the readings period answers hourly

Status: draft

Issue: [#171](https://github.com/sjlxndr/sensable/issues/171), deferred by
[units-retention.md](units-retention.md).

## Problem

Two routes pick a line's resolution by the window's length:

- `GET /devices/{id}/properties/{prop}/readings` with `resolution=auto` (`readings` in
  `app/src/sensable/api/routes.py`).
- `GET /panels/{id}/chart` (`panel_chart` in `app/src/sensable/panels/kinds/chart/route.py`).

A window of 2 days or less is answered from raw readings (`Storage.readings_raw`), unless it
holds more than the route's raw limit. `Storage.prune` deletes raw readings before the readings
cutoff (`_readings_cutoff`: the readings period, and never past the rollup watermark), and
keeps the hourly rollups (`readings_hourly`) indefinitely. So a short window wholly before the
cutoff is answered `raw` with no points, though its hourly averages are stored; one that
straddles the cutoff draws only the part after it.

The web never asks for such a window: every chart ends now, and the readings period is at
least 2 days (units-retention.md, Behavior 5). An API client may: both routes take any `from`
and `to`, and `docs/api/openapi.json` documents them.

## Current behavior

1. The readings route, for `auto`: `raw` when `to - from` is 2 days or less, then `hour` if the
   window holds more than `limit` raw readings; `hour` for a longer window. An `hour` answer
   keeps its last `limit` points. `raw` and `hour` asked for by name are answered as asked.
2. The chart route, per line: the same, with 9,000 (`CHART_RAW_LIMIT`) as the limit and no
   trimming of an `hour` answer.
3. `readings_hourly` holds a bucket for an hour only once that hour's raw readings were rolled
   up (`Storage.rollup`), and its readings are pruned only after that.

## Behaviors

1. **One rule for both routes.** A shared function picks a line's resolution and answers its
   points, for `auto` in the readings route and for every line of the chart route, each passing
   its own limit. What it does for a long window and for a window over the limit is unchanged.
2. **A pruned short window answers hourly.** A window of 2 days or less that holds at most
   `limit` raw readings is answered `hour` when `readings_hourly` holds a bucket for the line
   that lies wholly inside the window (`from <= bucket` and `bucket + 1h <= to`) and wholly
   before the line's earliest raw reading in the window, or anywhere wholly inside the window
   when it holds no raw reading. Such a bucket's readings were in the window and are no longer
   stored raw, which only pruning does (Current behavior 3). Otherwise it is answered `raw`, as
   now.
3. **The answer.** An `hour` answer from Behavior 2 is the same as for a long window:
   `Storage.readings_hourly` over the window, its last `limit` points in the readings route, all
   of them in the chart route. The response shapes are unchanged; `resolution` reads `hour`.
4. **Asked by name.** The readings route's `resolution=raw` and `resolution=hour` are answered
   as asked, as now.

## Threat model

- **What crosses the boundary.** `from` and `to`, from any viewer, as now. This change adds no
  input; it changes which stored rows answer a window the routes already accept.
- **Who controls it.** Any signed-in viewer.
- **What must be refused.** Nothing new. The refusals in place run before the resolution is
  picked and are untouched: a timestamp without a UTC offset and a `from` not before `to`
  (`query_window`, 422), a chart window over 366 days (422), an unknown or hidden device in the
  readings route (`get_device`, 404), and a hidden device's lines left out of the chart
  (chart-panel.md). The added query reads one
  device's hourly rows by their primary key, bounded by the window.

## Scope

### In scope

Acceptance criteria, each a storage test run on SQLite and on TimescaleDB:

1. **Wholly past the cutoff.** A 1-day window whose raw readings were pruned and whose hourly
   buckets remain is answered `hour` with those buckets, by the readings route (`auto`) and by
   the chart route.
2. **Straddling the cutoff.** A 2-day window with raw readings pruned in its first day and kept
   in its second is answered `hour`, covering both days, by both routes.
3. **Not pruned: no change.** Each of these is answered `raw`, by both routes:
   - a device whose first reading ever is inside the window (no earlier bucket);
   - a device that reported nothing for several hours inside the window (no bucket for them);
   - a window starting mid-hour, where the bucket of that hour holds readings only from before
     `from` and the next raw reading comes hours later.
4. **Over the limit: no change.** A 2-day window with more raw readings than the limit is still
   answered `hour`.
5. **Asked by name.** `resolution=raw` on a pruned window answers `raw` with no points.

### Out of scope

- Mixing resolutions in one line (hourly before the cutoff, raw after it).
- Any change to the web: it never asks for such a window.
- Pruning, rollup and the readings period's bounds.

### Deferred

None.

## Assumptions

- The test for "raw readings were pruned here" reads the stored rows (an hourly bucket with no
  raw reading under it) rather than the readings period, so neither route needs the site's
  retention settings, and a window before any prune is never affected.
- A pruned window is answered hourly whole rather than raw where raw remains: one resolution per
  line, as the response shape has.
