# Spec: dew point and absolute humidity from temperature and humidity

Status: implemented (PR #77; the calculated marker, PR #217). Decision record:
[ADR-0020](../adr/0020-derived-properties-computed-at-ingest.md).

## Audience

The owner, who checks the behavior against what was asked, and whoever writes the tests and
code for PR #77, who takes the acceptance criteria from here. Operators reading the CHANGELOG
land here to learn which devices get the new chart and what the upgrade migration does.

Where the stated constraints pull against each other:

- "Every device that can report temperature and humidity" against the unit gate: a device
  whose exposes give temperature in anything but °C gets no derived property.
- "Every device" against inputs read from the message alone: a site that turns off
  Zigbee2MQTT's `cache_state`, so that a message may carry one input without the other, gets
  derived values only from messages that carry both.
- "A third chart" against devices with more measurements: the derived chart is an extra chart,
  third only on a device with exactly temperature and humidity.
- ADR-0020's statement that charts, rollups, retention and alerts work on derived values
  unchanged against dashboard cards, which exclude derived properties by an explicit filter.
  Since [card-properties.md](card-properties.md) that filter holds for a card's automatic
  readings only: a card whose readings an admin chose may show a derived one, and the
  calculated marker covers that card.

## Problem

A thermometer/hygrometer such as the SONOFF SNZB-02WD reports `temperature` and `humidity`, and
its device page shows a chart for each. Relative humidity alone does not say how close the air
is to condensing, or how much water it holds compared with air at another temperature.

Requirements as stated by the owner (2026-11-29):

- Every device that can report temperature and humidity gets a third chart by default.
- The chart shows dew point by default and can be toggled to absolute humidity.
- Both are computed at ingest and stored (ADR-0020).

## Behavior

### Which devices

A device gets derived properties when its catalog properties (from `bridge/devices` exposes)
include both:

- `temperature`: numeric, unit `°C`
- `humidity`: numeric, unit `%`

| Property | Label | Unit |
|---|---|---|
| `dew_point` | Dew point | `°C` |
| `absolute_humidity` | Absolute humidity | `g/m³` |

Each is a `PropertySpec` with `type: numeric`, access 1 (`ACCESS_STATE`, published only), no
category and `derived: true`. A key the device's exposes already name is not derived: a device
reporting its own `dew_point` gets only `absolute_humidity` derived, and one reporting its own
`absolute_humidity` gets only `dew_point`. No configuration turns derivation on or off.

The registry adds the derived specs, directly after `humidity`, whenever it sets a device's
properties: when the catalog is applied and when devices are loaded from the database at
startup. Derived specs are never written to `devices.properties`, and no row written there
carries a `derived` key. Two changes make that hold: `apply_catalog` builds its stored rows
from the catalog's properties alone, not from the device's properties with derived ones
added, and `_spec_row` drops the `derived` field, which it would otherwise keep because it
drops only None. A spec built without the field reads as false. The column then holds only
what the catalog gave, so an older image reading it after a rollback sees the shape it knows,
and "the stored properties name a key" always means the device reports it itself.

Devices zbui knows only from state messages, with no catalog entry, get no derived properties.

### Formula

Magnus formula over water, Sonntag constants, with `T` the temperature in °C and `RH` the
relative humidity in %:

- saturation vapor pressure `es = 6.112 * exp(17.62 * T / (243.12 + T))` hPa
- vapor pressure `e = es * RH / 100`
- dew point `Td = 243.12 * ln(e / 6.112) / (17.62 - ln(e / 6.112))` °C
- absolute humidity `AH = 216.7 * e / (273.15 + T)` g/m³

Both are rounded to 2 decimal places. Reference points the tests pin: `T = 20`, `RH = 50` gives
`Td = 9.26` and `AH = 8.62`; `RH = 100` gives `Td = T`.

The formula is one function in `app/src/zbui/derived.py`, which takes `T` and `RH` and returns
each derived value or None for a refused one:

- Both are refused when `T` or `RH` is not a finite number (a JSON boolean is not a number),
  when `RH <= 0` or `RH > 105`, or when `T` is outside `[-45, 60]`, the range the Magnus
  constants hold for.
- `RH` in `(100, 105]` is taken as 100: a calibrated sensor can overshoot at saturation, which
  is where dew point matters most.
- Dew point alone is refused when it comes out below -45 °C, which a very low `RH` gives;
  absolute humidity does not depend on that range and is still returned.

### Ingest

On a state message for a device with derived properties, ingest reads `T` and `RH` from the
message itself and, for each derived property:

- with a value: stores it as a reading at the message's timestamp alongside the reported
  readings, sets it in the device's state, and puts it in the live event's state;
- refused, or an input missing from the message: stores no reading, and sets the key to null
  in the device's state and the live event, so the page shows "—" rather than a value from an
  older message.

Derived values are passed to alert evaluation with the reported values, so an alert rule may
name `dew_point` or `absolute_humidity`.

A payload key that names one of the device's derived properties is not the device's to set:
it stores no reading and does not reach the device's state or the live event. The stored raw
message stays exactly what Zigbee2MQTT sent, such a key included. Republish detection
(`docs/specs/republished-state.md`) compares the payload with stored state as now.

`DeviceOut.state`'s description changes from "Latest merged payload as published by Z2M." to
say it also holds derived properties. The live event's `state` is likewise the payload, less
any key that names a derived property, plus the derived keys; `docs/specs/heater-cycles.md`
says the same.

### Backfill

A new migration fills in derived history once. It applies to every device whose stored
properties name `temperature` in `°C` and `humidity` in `%`, and to each derived key those
stored properties do not name. For each such device and key:

- For every stored pair of `temperature` and `humidity` readings with the same timestamp, it
  inserts the derived reading. It applies the formula's refusals and the `RH` clamp. It cannot
  tell a reading stored from a JSON boolean (as 1 or 0) from a number and accepts that; a
  non-finite stored value is refused by the finite check.
- When the `rollup_watermark` kv row exists, for every hour before it, it inserts that hour's
  rollup row for the derived key only when the hour's count of stored same-timestamp pairs,
  counted before refusals, equals the count in the device's `temperature` rollup row for the
  same hour. That skips an hour whose raw readings were partly pruned; it also skips an hour
  where a message carried only one input, or with no `temperature` rollup row, and since
  `Storage.rollup` never revisits hours before the watermark, those hours stay without a
  derived rollup row. It never deletes or rewrites any other rollup row. With no watermark it
  inserts no rollup rows; the next `Storage.rollup` makes them. The row is built, per derived
  key, from the derived readings the hour yields after refusals, so its `count` is theirs; an
  hour where every pair is refused for that key gets no row.

It works device by device in batches of 10,000 pairs, inside the one transaction
`migrate.upgrade` opens. Startup waits for it; nothing in `compose.yaml` waits on the app's
healthcheck, so a slow backfill delays the app without restarting it. Measured for one device
with a year of one-minute readings: about 15 s on SQLite and about 110 s on TimescaleDB with
those readings in compressed chunks, where the inserts take nearly all the time. A backfill
that runs past about 90 seconds (three failed 30 s probes, the first one interval after start
and so already past the 20 s start period) shows the container unhealthy in `docker ps` until
it ends.

The downgrade selects devices and keys by the same rule, deletes their derived readings and
rollup rows, and removes the derived keys from those devices' `devices.last_state`.

The migration carries its own copy of the formula, the device rule and the table definitions,
so it keeps doing what it did when it was written when the application's copies change later.

### API

`PropertyOut` gains `derived: bool`, false for reported properties. Derived readings come from
the existing readings endpoint, `/devices/{id}/properties/{prop}/readings`, unchanged.

### Device page

- When both derived properties are present, the History section shows one chart for them,
  directly after the humidity chart, in place of a chart each. It opens on dew point.
- The chart's card holds a two-button group, labeled "Humidity measure", with "Dew point" and
  "Absolute humidity", styled and announced like the time-range buttons (`aria-pressed`).
  Choosing one clears the chart and loads that property's readings for the current time
  range. A response for a property no longer selected is dropped, and live updates append only
  to the selected property's series.
- Dew point follows the °C/°F setting as temperature does. Absolute humidity is always g/m³.
- A device with only one derived property shows it as an ordinary chart with no toggle.
- Current values lists each derived property with its label and unit, or "—" when null.

### Calculated marker

Requirement as stated by the owner (2026-12-09): a calculated value is marked as calculated,
as in "**Dew point** (calculated)", the name in bold and "(calculated)" in regular weight.

- Where the device page and a dashboard card name a derived property as the heading or term
  for its value, "(calculated)" follows the label in regular weight: the History chart's
  heading, the Current values term, and a card's reading term when the card's chosen
  readings include one. The label keeps the weight its place gives it, which is bold in the
  chart heading. The chart's accessible name, taken from its heading, includes the marker.
- The humidity measure buttons keep their plain labels: the heading above them carries the
  marker.
- Pickers, confirmation messages and sentences that name a property are unchanged.

### Elsewhere in the UI

- A card's automatic readings leave out derived properties: `primaryProperties` in
  `web/src/lib/format.ts` leaves out a property with `derived: true`. A card whose readings an
  admin chose ([card-properties.md](card-properties.md)) may show one.
- The panel property and compare pickers offer derived properties like any numeric property, so
  a cycles panel may compare against dew point. Since [chart-panel.md](chart-panel.md), a chart
  line may draw one, as any numeric property.

## Scope

### In scope

Acceptance criteria:

1. A catalog device exposing numeric `temperature` in °C and `humidity` in % has `dew_point` and
   `absolute_humidity` after `humidity` in the API's `properties`, with `derived: true`;
   reported properties have `derived: false`.
2. A device exposing its own `dew_point` gets only `absolute_humidity` derived, and one exposing
   its own `absolute_humidity` gets only `dew_point`; the reported key's readings are stored
   as before, one per message.
3. A device whose temperature is not in °C, or that lacks either input, gets no derived property.
4. Derived specs are present after a restart (loaded from the database) and absent from
   `devices.properties`, and no stored property row carries a `derived` key.
5. The formula function returns the reference values; refuses both for NaN, Infinity, a
   boolean, `RH` of 0, negative `RH`, `RH` above 105, and `T` below -45 or above 60; clamps
   `RH = 103` to 100; and at `T = 20`, `RH = 0.1` refuses dew point but returns absolute
   humidity. Tests in `app/tests/test_derived.py`.
6. A state message with both inputs stores both derived readings at the message timestamp with
   the formula's values, and the device state and live event carry them.
7. A state message with an input missing or out of range stores no derived reading, stores the
   reported readings, and sets the derived keys to null in the device state and live event,
   tested end to end with `RH = 150` on every storage leg. Non-finite input is tested at the
   formula, not end to end, because a message carrying one fails the whole write on some
   backends (#79): on SQLite a NaN reading violates `readings.value NOT NULL`, and on
   PostgreSQL the payload itself fails, since `messages.payload` and `devices.last_state` are
   JSON and the bare `NaN` or `Infinity` that `json.dumps` writes is not valid JSON there.
   Infinity on SQLite is stored, and the formula refuses it.
8. A payload carrying `dew_point` for a device where it is derived stores no reported
   `dew_point` reading and does not change the state's `dew_point`; the stored raw message
   keeps the key.
9. The raw message stored for a state message carries no derived keys it did not arrive with.
10. An alert rule on `dew_point` evaluates on derived values.
11. The backfill migration inserts derived readings for stored pairs, applying the formula's
    refusals and clamp; inserts derived rollup rows only for hours before the watermark whose
    pair count matches the temperature rollup count, skipping a partly pruned hour and one with
    a single-input message, and none without a watermark; builds each derived rollup row from
    the derived readings stored for that hour, so an hour where every pair is refused for a key
    gets no row for it; leaves every other rollup row unchanged; skips a key the device reports
    itself; and its downgrade removes the derived readings, rollup rows and `last_state` keys
    it selects. On TimescaleDB the test compresses the chunk holding the pairs before upgrading
    and again before downgrading. The tests live in `app/tests/test_derived_backfill.py`, which
    joins the storage-test list in `.github/local-suite` and both places AGENTS.md lists those
    files.
12. The device page shows one derived chart after humidity and no separate chart for either
    derived property, opening on dew point; the toggle switches it to absolute humidity and
    back, with `aria-pressed` on the chosen button, and a slow response for the property
    switched away from does not replace the shown series.
13. Dew point charts and values convert with the °F setting; absolute humidity does not.
14. A card's automatic readings include no derived property.
15. `docs/api/openapi.json` is regenerated; `CHANGELOG.md` has a line under Unreleased;
    `docs/architecture.md` lists ADR-0020 in its decision table and derived readings under
    Storage.
16. A derived property's chart heading, Current values term and card reading term read
    "<label> (calculated)", with "(calculated)" in regular weight; a reported property's heading
    and terms carry no marker.

### Out of scope

- Other derived quantities (heat index, VPD, wet bulb), and any configuration of derivation.
- Remembering the toggle's choice across page loads or devices.
- Derived values in a card's automatic readings.
- Recomputing stored derived values if the formula changes.
- The calculated marker in pickers, confirmation messages, sentences and a chart panel's line
  legend, whose label an admin may set.
- Devices without a catalog entry, and messages stored before a device's catalog entry arrived.
- Reading a missing input from the device's earlier state.
- Making a message with a non-finite value storable (#79).

### Deferred

None yet.

### Assumptions

- Property keys `dew_point` and `absolute_humidity`, matching Zigbee2MQTT's naming style, so a
  device that reports either itself is detected by its key.
- Inputs gated on unit `°C` and `%`; Zigbee2MQTT reports temperature in °C.
- Magnus with Sonntag constants (17.62, 243.12), valid -45 to 60 °C; inputs outside that range
  are refused rather than extrapolated.
- `RH` of 0 or below is refused (dew point is undefined there); `RH` in (100, 105] is clamped
  to 100, and above 105 is refused as a fault.
- Values rounded to 2 decimals.
- Inputs come from the message alone. Zigbee2MQTT's `cache_state` is on by default and sends
  the full cached state in each message (`docs/specs/heater-cycles.md`); a site with it off is
  falsified by a device whose messages carry one input at a time.
- A refused or missing derived value is null in state, not the last good value.
- Derived specs live in memory only, added by the registry, so a rollback to an image without
  this change reads `devices.properties` unchanged.
- The toggle resets to dew point on each page load.
- The migration writes no `last_state`, so until a device's first message after the upgrade
  its derived keys are absent from state and Current values leaves those rows out.
- The two derived properties share one chart only when both are derived.
- Panel and compare pickers offer derived properties.
- The calculated marker sits on the display of a value, not in pickers or sentences, where
  "(calculated)" would sit beside a unit's parentheses or read oddly mid-sentence.
- The Current values and card terms stay in their regular muted style, so the marker is the
  only difference there; only the chart heading is bold.
- The backfill is an Alembic migration with its own copies of the formula, the device rule and
  the tables, run in one transaction with startup waiting on it, in batches of 10,000 pairs.
- TimescaleDB 2.11 or later, for inserts into and deletes from compressed chunks;
  `.github/local-suite` pins 2.32.1.
- PR #75 adds migration `0005_panels`, edits the same storage-test lists in AGENTS.md, and
  also touches CHANGELOG.md, `docs/architecture.md` and `docs/specs/heater-cycles.md`;
  whichever merges second renumbers its migration, chains onto the other and resolves those
  files.
- PR #80 merged first with `docs/adr/0019-local-suite-attested-before-merge.md`, so this
  change's decision record is ADR-0020.

## Threat model

Device payloads are controlled by whoever can publish to the broker or pair a device, and so
are the exposes in `bridge/devices`, at the same broker-ACL trust level. What crosses the
boundary here is two numbers per message, the exposes' unit strings that decide which devices
get derived properties, and any payload key that collides with a derived one.

Refusals, each an acceptance criterion:

- Python's `json.loads` accepts `NaN` and `Infinity`; a non-finite input yields no derived
  value (criterion 5).
- A boolean or an out-of-range input yields no derived value (criteria 5 and 7).
- A payload cannot set a derived property's reading or state (criterion 8).

Derivation adds no endpoint or permission. `.github/local-suite` already runs dependency
scanning (`pip-audit`, `npm audit`) and secret scanning (gitleaks); this change adds no
dependency.
