# Spec: a short window past the readings period answers hourly

Status: implemented (PR #320)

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
keeps the hourly rollups (the `readings_hourly` table) indefinitely. So a short window wholly
before the cutoff is answered `raw` with no points, though its hourly averages are stored; one
that straddles the cutoff draws only the part after it.

An API client meets this with any past `from` and `to`: both routes take them, and
`docs/api/openapi.json` documents them. The web's charts all end now, so the web meets it only
where the readings period is under 2 days. `PATCH` refuses such a period (units-retention.md,
Behavior 5), but `Retention.readings` in `config/sensable.yaml` has no lower bound, and a site
whose units and retention are still set by the file takes it as written.

## Current behavior

1. The readings route, for `auto`: `raw` when `to - from` is 2 days or less, then `hour` if the
   window holds more than `limit` raw readings; `hour` for a longer window. An `hour` answer
   keeps its last `limit` points. `raw` and `hour` asked for by name are answered as asked.
2. The chart route, per line: the same, with 9,000 (`CHART_RAW_LIMIT`) as the limit and no
   trimming of an `hour` answer.
3. The `readings_hourly` table holds a bucket for an hour only once that hour's raw readings
   were rolled up (`Storage.rollup`), and readings are pruned only after that. Nothing else in
   the tree removes raw readings from under a stored bucket.
4. The Settings page's confirmation for a shorter readings period says "charts of two days or
   less further back, and appliance cycles before then, show nothing" (`UnitsRetention.svelte`,
   units-retention.md Behavior 8).

## Behaviors

1. **One rule for both routes.** One function in core code (`app/src/sensable/api/series.py`),
   which the chart kind imports, picks a line's resolution and answers its points: for `auto`
   in the readings route and for every line of the chart route, each passing its own limit.
   What it does for a long window and for a window over the limit is unchanged.
2. **A pruned short window answers hourly.** A window of 2 days or less that holds at most
   `limit` raw readings is answered `hour` when the `readings_hourly` table (stored rollups,
   not the live buckets `Storage.readings_hourly` builds from raw readings) holds a bucket for
   the line that lies wholly inside the window (`from <= bucket` and `bucket + 1h <= to`) and
   wholly before the line's earliest raw reading in the window (`bucket + 1h <=` that reading's
   time), or anywhere wholly inside the window when the window holds no raw reading. Such a
   bucket's readings were in the window and are no longer stored raw, which only pruning does
   (Current behavior 3). Otherwise it is answered `raw`, as now. The check is one query on the
   table's primary key, run only when the window's earliest raw reading is at least an hour
   after `from`, or there is none.
3. **The answer.** An `hour` answer from Behavior 2 is the same as for a long window:
   `Storage.readings_hourly` over the window, its last `limit` points in the readings route, all
   of them in the chart route. The response shapes are unchanged; `resolution` reads `hour`.
4. **Asked by name.** The readings route's `resolution=raw` and `resolution=hour` are answered
   as asked, as now.
5. **Descriptions.** Both routes' OpenAPI descriptions, and chart-panel.md's passage on a
   line's `resolution`, add the pruned window. `docs/api/openapi.json` is regenerated.
6. **The confirmation's copy.** The Settings page's confirmation for a shorter readings period
   reads "Readings older than 90 days are gone: charts further back show hourly averages, and
   appliance cycles before then show nothing. It cannot be undone." units-retention.md Behavior
   8 and its Deferred entry for #171 are amended to match.

## Threat model

- **What crosses the boundary.** `from` and `to`, from any viewer, as now. This change adds no
  input; it changes which stored rows answer a window the routes already accept.
- **Who controls it.** Any signed-in viewer.
- **What must be refused.** Nothing new. The refusals in place run before the resolution is
  picked and are untouched: a timestamp without a UTC offset and a `from` not before `to`
  (`query_window`, 422, `test_readings_validation` in `app/tests/test_api.py`), a chart window
  over 366 days (422), an unknown or hidden device in the readings route (`get_device`, 404),
  and a hidden device's lines left out of the chart
  (`test_a_hidden_line_is_left_out_and_leaks_nothing` in the chart kind's tests). The added
  query reads one device's stored hourly rows by their primary key, bounded by the window.

## Scope

### In scope

Acceptance criteria. The readings route's are tests in `app/tests/test_units_retention.py`, and
the chart route's in the chart kind's `tests/test_chart.py`; both run on SQLite and on
TimescaleDB in the local suite.

1. **Wholly past the cutoff.** A 1-day window whose raw readings were pruned and whose hourly
   buckets remain is answered `hour` with those buckets, by the readings route (`auto`) and by
   the chart route.
2. **Straddling the cutoff.** A 2-day window with raw readings pruned in its first day and kept
   in its second is answered `hour`, covering both days, by both routes.
3. **Not pruned: no change.** Each of these is answered `raw`, by both routes:
   - a device whose first reading ever is inside the window (no earlier bucket);
   - a device that reported nothing for several hours inside the window (no bucket for them);
   - a window starting mid-hour, where the bucket of that hour holds readings only from before
     `from` and the next raw reading comes hours later;
   - a window with no raw reading and no bucket (empty).
4. **Over the limit: no change.** A 2-day window with more raw readings than the limit is still
   answered `hour`.
5. **The readings route's limit and names.** A pruned window answered `hour` keeps its last
   `limit` buckets. `resolution=raw` on a pruned window answers `raw` with no points;
   `resolution=hour` answers its buckets.
6. **Descriptions and copy.** `test_openapi_in_sync` passes with the new descriptions, and the
   Settings confirmation test in `web/src/components/SiteSettings.test.ts` asserts the new copy.
7. **Release readiness.** #171 was the last open item in `docs/release-readiness.md`, which
   this change deletes, as that document asks ("delete this file when the last one is done").

### Out of scope

- Mixing resolutions in one line (hourly before the cutoff, raw after it).
- A pruned window that holds no whole hour (under an hour, or up to 2 hours placed so that no
  whole hour fits): hourly averages cannot answer it, and it stays `raw`.
- How the web asks for windows: it gains the fallback through the routes unchanged.
- Pruning, rollup and the readings period's bounds, including a lower bound in the file.

### Deferred

None.

## Assumptions

- The test for "raw readings were pruned here" reads the stored rows (a stored bucket with no
  raw reading under it) rather than the readings period, so neither route needs the site's
  retention settings, and a window before any prune is never affected.
- It misses some pruning and fails safe, answering `raw` as now: a cutoff that falls inside the
  only pruned hour (its bucket is not wholly before the earliest raw reading), and a late
  reading older than the rollup watermark, which is never rolled up and stands as the earliest
  raw reading until the next prune removes it.
- A pruned window is answered hourly whole rather than raw where raw remains: one resolution per
  line, as the response shape has.
