# Spec: on/off cycle tracking with an outdoor comparison

Status: implemented (PR #13). Configured as a panel since PR #15, per [panels.md](panels.md).

Superseded in part by [location-panels.md](location-panels.md): panels now live on locations,
in a top-level `panels:` list or the `panels` table, with each kind's settings under
`settings` (including the device it reads), and their routes are `/api/v1/panels/{id}/...`.
The device page shows no panels. That move kept the cycles calculation, its response fields
and the compare series, and added the summary line on the dashboard.

Superseded by [chart-panel.md](chart-panel.md): the `cycles` kind, its routes, the daily
figures, the compare series and the dashboard summary are removed. The plug carries a
`powered_appliance` designation (its appliance's name, property and threshold), and a `chart`
panel draws thermometer lines with that appliance's running periods shaded behind them. Running
periods are derived from `readings` as cycles were, now ending at a stale device's last reading.

## Problem

A greenhouse heater with its own thermostat sits on a smart plug. People want to know how often
the heater clicks on, how long it stays on, and how that relates to the outside temperature.
The plug reports `power` (watts); the heater's thermostat cycles the load while the plug stays
switched on, so the plug's `state` alone does not show the cycles. The power reading does.

Requirements as stated by the owner:

- Track how many times the heater clicks on and the average length of time it stays on.
- Analyze that against the outside temperature, both as a daily summary and as an overlay on
  the time chart.

## Behavior

### Configuration

Cycle tracking is a panel of kind `cycles` on a device override ([panels.md](panels.md)):

```yaml
devices:
  greenhouse_plug:
    label: "Heater outlet"
    panels:
      - kind: cycles
        property: power        # required; a numeric or binary property of this device
        above: 50              # a reading strictly above this counts as "on"; default 0
        compare:               # optional reference series, e.g. outdoor temperature
          device: outdoor_th   # friendly name or IEEE address
          property: temperature
```

`above` is in the property's stored unit: the value as Zigbee2MQTT reports it (watts for
`power`), with binary properties stored as 1/0, so the default `above: 0` works for them
unchanged. For `power`, set it between the heater's idle draw and its heating draw. A property
the device never reports, or one that is never stored (enum, text), simply yields no cycles.

`site.timezone` is validated as an IANA zone name when the config loads, since the daily view
now depends on it server-side; an unknown zone fails config validation.

### Detection

- Each stored reading of the configured property is "on" when `value > above`, otherwise "off".
  Readings are ordered by `ts`, and readings with an identical `ts` by `value` ascending, so the
  higher value is the later one.
- A cycle starts at the first on-reading after an off-reading, and ends at the first off-reading
  after that. Repeated readings in the same state change nothing.
- The state at the start of a window is the state of the last reading strictly before `from`
  (in the same ordering), fetched as its own indexed lookup. With no earlier reading it is off.
  A reading exactly at `from` is inside the window.
- A cycle **belongs** to the window (or day) in which it started. Its **length** is its full
  length, from its start to its end, even when it ends after the window; its end is found by
  looking past the window for the first off-reading.
- Within a window `[from, to)`:
  - **starts**: cycles that belong to the window.
  - **completed**: those of them that have ended (by now).
  - **average on-time** (`avg_on_seconds`): mean length of the completed ones; null when there
    are none.
  - **on-time** (`on_seconds`): total time on inside the window, clipped to the window and to
    the current time. A cycle already running at `from` adds its part inside the window to
    on-time but is not a start.

The same rules give the same numbers whether a day is asked for through `/cycles` (with that
day's local bounds) or read from `/cycles/daily`.

### API

Both endpoints need the viewer role, like the readings endpoint, and use RFC 3339 UTC. A panel
id the device does not have is a 404. Elsewhere in this spec, `/cycles` and `/cycles/daily` are
short for the two paths below.

`GET /api/v1/devices/{device_id}/panels/{panel_id}/cycles?from=&to=&intervals=`

- `from` defaults to 24 hours before `to`; `to` defaults to now. The response echoes the
  requested `from` and `to`; a `to` in the future only means the clip at now applies.
- Validation is on the requested values: both need a UTC offset, `from < to`, and the window is
  at most 366 days; with `intervals=true`, at most 31 days.
- Returns `device_id`, `panel_id`, `property`, `above`, `from`, `to`, `starts`, `completed`,
  `avg_on_seconds`, `on_seconds`, and, only when `intervals=true`, `intervals`: the window's
  on-periods as `{start, end, ongoing}`, clipped to the window and to now. `ongoing` is true
  only for a cycle that is still on now; its `end` is then `to` or now, whichever is earlier. A
  cycle that ended after `to` is clipped but not ongoing. `ongoing` is what lets the page say
  "still on" even for a cycle carried in from before the window, which counts in neither
  `starts` nor `completed`.

`GET /api/v1/devices/{device_id}/panels/{panel_id}/cycles/daily?days=`

- `days` is 1 to 366, default 30. Days are calendar days in `site.timezone`, ending with today
  (which is partial). Day bounds are local midnights converted to UTC, so a DST-change day is
  23 or 25 hours long.
- Returns `device_id`, `panel_id`, `property`, `timezone`, `compare`
  (`{device_id, property, unit}` or null), and `items`, one per day, oldest first: `date`
  (YYYY-MM-DD), `starts`, `completed`, `avg_on_seconds`, `on_seconds`, `compare_min`,
  `compare_avg`, `compare_max`.
- `compare_*` come from the compare property's hourly series for the hours of that day (the
  existing `Storage.readings_hourly`: rolled-up hours from the rollup table, hours after the
  rollup watermark computed live); avg is weighted by reading count. All three are null when
  there is no compare series or no data that day.

`compare` resolves through the registry by friendly name or IEEE address. A compare device that
is unknown or hidden resolves to null, in `DeviceOut` and in `/cycles/daily` alike, so a hidden
device's data never leaves through a compare link. Once device settings are managed in zbui, a
panel stores its compare device by IEEE address only ([device-settings.md](device-settings.md)).

Each cycles panel appears in `DeviceOut.panels` ([panels.md](panels.md)) as
`{kind, id, title, property, above, compare: {device_id, property} | null}`, so the frontend
knows which devices to show cycle views for.

### Frontend (device page)

Shown for each cycles panel, as a section headed by the panel's title that follows the page's
time-range buttons:

- **Summary** for the selected range: starts, average on-time, total on-time and the share of the
  range spent on.
- **Overlay chart** (24 h, 7 days, 30 days only): the compare series, with the cycle's
  on-periods shaded behind the line. Without a resolvable `compare`, the shading goes on the
  cycle property's own chart instead. Not shown for the 1-year range. Shading is drawn in a
  uPlot `drawClear` hook from a theme token (`--chart-shade`) defined for light and dark, with a
  solid strip in `--chart-bar` along the bottom of each period as the mark that meets 3:1
  contrast. The shading is not the only carrier of the information: a collapsed list under the
  chart gives each period's start, end and length as text.
- The summary and the shading reload when a live state event for the cycle device arrives, at
  most once every 30 seconds, so a running cycle does not go stale.
- **Daily summary**: a chart of daily on-time (bars) against the compare series' daily minimum
  (line), and a table with one row per day: date, starts, average on-time, total on-time, and
  the compare series' min/avg/max. Compare labels come from the compare device's label and
  property name, not a fixed "outdoor". Without a resolvable `compare`, the line and the three
  compare columns are left out. The chart is `aria-hidden`; the table carries the data for
  assistive tech. Today's row is marked "so far". Days shown: 7 for the 24 h and 7-day ranges,
  30 for 30 days, 365 for 1 year. The daily view reloads when the range changes, not on live
  events.
- Temperatures follow the user's unit preference. Durations display as `h m` / `m s`.
- Every time on the page, chart axes included, is shown in `site.timezone`, never the browser's
  zone: the API stays UTC and the browser formats with the site's zone. This covers the existing
  history charts too, so the overlay's axis and the daily table agree.

## Scope

### In scope (acceptance criteria)

1. A cycles panel has the fields above (`property` required, `above` default 0, `compare`
   optional), documented in `config/zbui.example.yaml`, `config/zbui.schema.json`
   and `docs/architecture.md`.
2. `Site.timezone` rejects a name that is not an IANA zone, and its description in
   `config.py`, `config/zbui.example.yaml` and `docs/architecture.md` no longer says it is for
   display only.
3. Detection matches the rules above, tested against: an empty window; a cycle wholly inside; a
   cycle running at `from`; a cycle running past `to` (a start, length found past the window,
   on-time clipped); a cycle still running now (a start, not completed); repeated same-state
   readings; a reading exactly at `above` (off); a reading exactly at `from` (inside); a
   reading exactly at `to` (outside); a state carried in from before the window; no earlier
   reading with the first reading on; a cycle entirely before `from` (no effect); two readings
   with the same `ts`.
4. `/cycles` returns the fields above, defaults to the 24 hours ending now, echoes the requested
   window, clips on-time at now, and includes `intervals` only when asked for.
   `/cycles/daily` defaults to 30 days.
5. `/cycles/daily` splits days at local midnights in `site.timezone` (including a DST-change
   day), attributes cycles to their start day with their full length, splits on-time across
   midnight, matches `/cycles` for the same local day, and fills `compare_*` (count-weighted
   avg, the not-yet-rolled-up hours included) from the compare device, with `compare` null for
   an unknown or hidden compare device.
6. A cycles panel in `DeviceOut.panels` has `compare` null for an unknown or hidden compare
   device.
7. Every refusal in the threat model has a test, shown failing with its check removed.
8. The device page shows the summary, overlay and daily views for a configured device, and
   nothing new for others. Checked with `npm run lint`, `npm run check` and `npm run build`, and
   against a running stack (simulator, plug `power` driven with `./zbui sim set`) in a headless
   browser, in both themes, including keyboard reach of the new controls. Observed there: the
   summary changing after a driven power change (live reload), and the daily table's row count
   following the range (7, 7, 30, 365).
9. The cycle tests run on SQLite locally and on PostgreSQL and TimescaleDB in CI: the
   `storage-postgres` job's test list in `.github/workflows/ci.yml` gains the new test file.
10. `docs/api/openapi.json` is regenerated; `CHANGELOG.md` has a line under *Unreleased*,
    including that an invalid `site.timezone` now fails config validation.

### Out of scope

- Alerts on cycle behavior (too many cycles, heater stuck on).
- Debouncing: hysteresis on `above`, or a minimum on-time to count a cycle.
- A dashboard widget, CSV export, or energy cost.
- Simulator changes to model a thermostat; verification drives the plug's power directly.
- A new ADR for cycle detection or display: those choices are recorded here. The panel decision
  is ADR-0014.

### Deferred

- A plug that goes offline while on keeps that cycle running until its next reading, inflating
  on-time. Treating long gaps as unknown would fix it.
- If the year-long views prove slow (see Assumptions), store transitions at ingest in their own
  table instead of deriving them per request.

### Assumptions

- The signal is the plug's `power` with a threshold, not its `state`: the app never switches the
  heater by itself (the only caller of `Ingest.publish_set` is the operator command route, behind
  `features.control`, off by default per ADR-0010), so "clicks on" is the heater's own
  thermostat. A threshold on `power` also covers manual switching (off is 0 W).
- Detection runs in SQL with `LAG()` so only state changes are returned; SQLite (3.25+) and
  PostgreSQL both support it. The database still scans every reading of the property in the
  window over the `(device_id, property, ts)` index, so a 1-year view scans a year of rows per
  request. Falsified by the real plug's yearly row count making `/cycles/daily?days=365` slow
  (more than about a second) on SQLite or on compressed TimescaleDB chunks.
- Zigbee2MQTT publishes the device's cached state with each message, and ingest stores every
  numeric key, so a `power` value can be stored again unchanged. Repeats in the same state are
  harmless. A message reporting `state: OFF` with the last cached `power` delays that edge until
  the 0 W reading arrives. Falsified by the real plug's stored `power` showing transitions that
  never happened.
- Duration precision is the plug's reporting interval: a cycle is only seen to start or end when
  a reading arrives, and a cycle shorter than the interval can be missed. Falsified by a
  captured trace of the real plug against a known heater cycle.
- Daily compare values use hourly rollups, so in a site timezone with a non-whole-hour UTC
  offset a day's boundary is off by that fraction of an hour.
- Detection reads full-resolution readings, so it sees only what `retention.readings` (default
  365 days) keeps: older days report no cycles, and a state older than retention is not carried
  in.
- Live reload keys on the cycle property appearing in an SSE state event, which carries the
  device's MQTT payload, less any key that names a derived property, plus the derived
  properties ([derived-humidity.md](derived-humidity.md)). With Zigbee2MQTT's `cache_state` at its
  default (on; the generated config does not set it), each message carries the device's full
  cached state, so `power` is in every message. Falsified by a plug message without `power`,
  which would leave the shading stale until the next one that has it.
- IANA zone data comes from the host (`python:3.13-slim` ships it), not a `tzdata` dependency.
  Falsified by a deployment on a host without zone data, where config load would fail.
- The daily table lists days newest first (the API returns them oldest first); it scrolls inside
  a keyboard-focusable region so 365 rows do not push the rest of the page away.

## Threat model

What crosses the boundary: query parameters from authenticated users (anyone on the allowlist,
viewer role and up). Readings themselves are already ingested and validated today; this change
adds no new ingest path and no write.

What must be refused:

- Unauthenticated (401) or unlisted (403) callers, by the existing dependencies.
- An unknown or hidden device: 404.
- A panel id the device does not have: 404.
- A hidden compare device: never read; `compare` is null.
- Timestamps without a UTC offset, `from` not before `to`, a window over 366 days, or a window
  over 31 days with `intervals=true`: 422.
- `days` outside 1 to 366: 422.
