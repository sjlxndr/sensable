# Spec: on/off cycle tracking with an outdoor comparison

Status: draft. Feature branch `feature/heater-cycles`.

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

A device override gains an optional `cycles` block:

```yaml
devices:
  greenhouse_plug:
    label: "Heater outlet"
    cycles:
      property: power          # any numeric or binary property of this device
      above: 50                # a reading strictly above this counts as "on"; default 0
      compare:                 # optional reference series, e.g. outdoor temperature
        device: outdoor_th     # friendly name or IEEE address
        property: temperature
```

`above` is in the property's stored unit (SI; watts for `power`). Binary properties are stored
as 1/0, so the default `above: 0` works for them unchanged. For `power`, set it between the
heater's idle draw and its heating draw.

### Detection

- Each stored reading of the configured property is "on" when `value > above`, otherwise "off".
- A cycle starts at the first on-reading after an off-reading, and ends at the first off-reading
  after that. Repeated readings in the same state change nothing.
- The state at the start of a window is the state of the last reading before the window. With
  no earlier reading it is off.
- Within a window `[from, to)`, where `to` is capped at the current time:
  - **starts**: off-to-on changes inside the window.
  - **on-time**: total time on, clipped to the window (a cycle already running at `from`, or
    still running at `to`, counts only its part inside the window).
  - **completed cycles**: cycles whose start and end are both inside the window.
  - **average on-time**: mean length of the completed cycles; null when there are none.

### API

Both endpoints need the viewer role, like the readings endpoint, and use RFC 3339 UTC.

`GET /api/v1/devices/{device_id}/cycles?from=&to=&intervals=`

- `from` defaults to 24 hours before `to`; `to` defaults to now.
- Returns `device_id`, `property`, `above`, `from`, `to`, `starts`, `completed`,
  `avg_on_seconds`, `on_seconds`, and, only when `intervals=true`, `intervals`: the window's
  on-periods as `{start, end}`, clipped to the window.

`GET /api/v1/devices/{device_id}/cycles/daily?days=`

- `days` is 1 to 366, default 30. Days are calendar days in `site.timezone`, ending with today
  (which is partial).
- Returns `device_id`, `property`, `timezone`, `compare` (`{device_id, property, unit}` or null),
  and `items`, one per day, oldest first: `date` (YYYY-MM-DD), `starts`, `completed`,
  `avg_on_seconds`, `on_seconds`, `compare_min`, `compare_avg`, `compare_max`.
- Per-day rules: a cycle counts toward `starts`, `completed` and `avg_on_seconds` on the day it
  started, even when it ends the next day. `on_seconds` is the on-time inside that day.
- `compare_*` come from the compare property's hourly series for the hours of that day (the
  existing `Storage.readings_hourly`: completed hours from rollups, the current hour live); avg
  is weighted by reading count. All three are null when there is no compare series or no data.

`DeviceOut` gains `cycles`: `{property, above, compare: {device_id, property} | null}` or null,
so the frontend knows which devices to show cycle views for. A `compare.device` that matches no
known, visible device yields `compare: null`.

### Frontend (device page)

Shown only when `device.cycles` is set, as a "Cycles" section that follows the page's time-range
buttons:

- **Summary** for the selected range: starts, average on-time, total on-time and the share of the
  range spent on.
- **Overlay chart** (24 h, 7 days, 30 days): the compare series, with the on-periods shaded
  behind the line. For the 1-year range the overlay is not shown (shading would be noise).
  Without a resolvable `compare`, the shading goes on the cycle property's own chart instead.
- **Daily summary**: a chart of daily on-time (bars) against the outdoor low (line), and a table
  with one row per day: date, starts, average on-time, total on-time, outdoor low/avg/high. The
  chart is `aria-hidden`; the table carries the data for assistive tech. Days shown: 7 for the
  24 h and 7-day ranges, 30 for 30 days, 365 for 1 year.
- Temperatures follow the user's unit preference. Durations display as `h m` / `m s`.

## Scope

### In scope (acceptance criteria)

1. `DeviceOverride.cycles` exists with the fields above, documented in
   `config/zbui.example.yaml` and in `config/zbui.schema.json`.
2. Detection matches the rules above, tested against: an empty window, a cycle wholly inside,
   a cycle running at `from`, a cycle running at `to`, repeated same-state readings, readings
   exactly at `above` (off), and a state carried in from before the window.
3. `/cycles` returns the fields above; `intervals` appears only when asked for.
4. `/cycles/daily` splits days in `site.timezone`, attributes cycles to their start day, splits
   on-time across midnight, and fills `compare_*` from the compare device.
5. `DeviceOut.cycles` is present for a configured device and null otherwise.
6. Every refusal in the threat model has a test.
7. The device page shows the summary, overlay and daily views for a configured device, and
   nothing new for others; `npm run lint`, `npm run check` and `npm run build` pass.
8. `docs/api/openapi.json` is regenerated; the storage query passes on SQLite, PostgreSQL and
   TimescaleDB.

### Out of scope

- Alerts on cycle behavior (too many cycles, heater stuck on).
- Debouncing: hysteresis on `above`, or a minimum on-time to count a cycle.
- More than one `cycles` block per device.
- A dashboard widget, CSV export, or energy cost.
- Simulator changes to model a thermostat; verification drives the plug's power directly.

### Deferred

- A plug that goes offline while on keeps that cycle running until its next reading, inflating
  on-time. Treating long gaps as unknown would fix it.

### Assumptions

- The signal is the plug's `power` with a threshold, not its `state`: the app never switches the
  heater automatically (control is manual and off by default, ADR-0010), so "clicks on" is the
  heater's own thermostat. A threshold on `power` also covers manual switching (off is 0 W).
- Detection runs in SQL with `LAG()` so only state changes are fetched; SQLite (3.25+) and
  PostgreSQL both support it. No new table or rollup.
- Daily outdoor values use hourly rollups, so in a site timezone with a non-whole-hour UTC
  offset a day's boundary is off by that fraction of an hour.
- Duration precision is the plug's reporting interval: a cycle is only seen to start or end when
  a reading arrives.
- `/cycles` accepts windows up to 366 days, the same cap as `/cycles/daily`. Detection reads
  full-resolution readings, so it sees only what `retention.readings` (default 365 days) keeps:
  older days report no cycles, and a state older than retention is not carried in.

## Threat model

What crosses the boundary: query parameters from authenticated users (anyone on the allowlist,
viewer role and up). Readings themselves are already ingested and validated today; this change
adds no new ingest path and no write.

What must be refused:

- Unauthenticated (401) or unlisted (403) callers, by the existing dependencies.
- An unknown or hidden device: 404.
- A device without a `cycles` block: 404 with a detail saying cycle tracking is not configured.
- Timestamps without a UTC offset, `from` not before `to`, or a window over 366 days: 422.
- `days` outside 1 to 366: 422.
