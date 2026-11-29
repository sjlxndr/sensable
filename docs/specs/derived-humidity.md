# Spec: dew point and absolute humidity from temperature and humidity

Status: spec, in review. Feature branch `feature/derived-humidity`. Decision record:
[ADR-0019](../adr/0019-derived-properties-computed-at-ingest.md).

## Problem

A thermometer/hygrometer such as the SONOFF SNZB-02WD reports `temperature` and `humidity`, and
its device page shows a chart for each. Relative humidity alone does not say how close the air
is to condensing, or how much water it holds compared with air at another temperature.

Requirements as stated by the owner (2026-11-29):

- Every device that can report temperature and humidity gets a third chart by default.
- The chart shows dew point by default and can be toggled to absolute humidity.
- Both are computed at ingest and stored (ADR-0019).

## Behavior

### Which devices

The catalog adds two derived properties to a device when its exposes include both:

- `temperature`: numeric, unit `°C`
- `humidity`: numeric, unit `%`

| Property | Label | Unit |
|---|---|---|
| `dew_point` | Dew point | `°C` |
| `absolute_humidity` | Absolute humidity | `g/m³` |

Each is a `PropertySpec` with `type: numeric`, read-only access, no category and
`derived: true`, placed directly after `humidity` in the device's property order. A property
the device's exposes already name is not derived: the device's own `dew_point` wins, and only
`absolute_humidity` is added. No configuration turns derivation on or off.

Devices zbui knows only from state messages, with no catalog entry, get no derived properties.

### Formula

Magnus formula over water, Sonntag constants, with `T` the temperature in °C and `RH` the
relative humidity in %:

- saturation vapor pressure `es = 6.112 · exp(17.62 · T / (243.12 + T))` hPa
- vapor pressure `e = es · RH / 100`
- dew point `Td = 243.12 · ln(e / 6.112) / (17.62 − ln(e / 6.112))` °C
- absolute humidity `AH = 216.7 · e / (273.15 + T)` g/m³

Both are rounded to 2 decimal places when stored. Reference points the tests pin: `T = 20`,
`RH = 50` gives `Td ≈ 9.26` and `AH ≈ 8.62`; `RH = 100` gives `Td = T`.

### Ingest

When a state message for a device with derived properties carries both inputs as finite
numbers, ingest computes each derived value and:

- stores it as a reading with the message's timestamp, alongside the reported readings;
- adds it to the device's state and to the state on the live event, so the Current values list
  and a live chart see it as they see a reported property;
- passes it to alert evaluation with the reported values, so an alert rule may name
  `dew_point` or `absolute_humidity`.

The stored raw message stays exactly what Zigbee2MQTT sent. Republish detection
(`docs/specs/republished-state.md`) compares the payload with stored state as now; derived keys
are never in a payload, so they do not affect it.

No derived value is computed, and none is stored, when:

- either input is missing from the message, or is not a finite number (a JSON boolean is not a
  number);
- `RH` is not in `(0, 100]`;
- `T` is outside `[-45, 60]`, the range the Magnus constants hold for;
- the computed dew point is below -45 °C, which a very low `RH` gives.

A message that is refused this way still stores its reported readings.

### Backfill

A new migration fills in derived history once, for every device whose stored properties name
`temperature` in `°C` and `humidity` in `%`. For each derived property that device's stored
properties do not already name:

- For every stored pair of `temperature` and `humidity` readings with the same timestamp, it
  inserts the derived reading, under the same refusals as ingest.
- For every hour before the rollup watermark that has derived readings, it inserts that hour's
  rollup row for the derived property only. It never deletes or rewrites rollup rows of any
  other property, since their hour's raw readings may already be pruned.

Hours whose raw readings were already pruned get no derived values. The downgrade deletes the
derived readings and rollup rows of the same devices and properties.

The migration carries its own copy of the formula and the device rule, so it keeps doing what
it did when it was written when the application's copy changes later.

### API

`PropertyOut` gains `derived: bool`, false for reported properties. Derived readings come from
the existing readings endpoint, `/devices/{id}/properties/{prop}/readings`, unchanged.

### Device page

- The History section shows one chart for the derived pair, directly after the humidity chart.
  It opens on dew point.
- The chart's card holds a two-button group, labeled "Humidity measure", with "Dew point" and
  "Absolute humidity", styled and announced like the time-range buttons (`aria-pressed`).
  Choosing one redraws the chart from that property's readings for the current time range.
- Dew point follows the °C/°F setting as temperature does. Absolute humidity is always g/m³.
- A device whose own `dew_point` is reported, with only `absolute_humidity` derived, shows each
  as an ordinary chart with no toggle.
- Current values lists both derived properties with their labels and units.

Dashboard cards do not show derived properties.

## Scope

### In scope

Acceptance criteria:

1. A catalog device exposing numeric `temperature` in °C and `humidity` in % gets `dew_point` and
   `absolute_humidity` after `humidity`, with `derived: true`, in the API's `properties`.
2. A device exposing its own `dew_point` gets only `absolute_humidity` derived, and its reported
   `dew_point` readings are stored as before, with no second reading per message.
3. A device whose temperature is not in °C, or that lacks either input, gets no derived property.
4. A state message with both inputs stores both derived readings at the message timestamp,
   with the formula's values, and the live event and device state carry them.
5. Each refusal under Ingest stores no derived reading and still stores the reported ones:
   missing input, non-finite input, boolean input, `RH` of 0 and above 100, `T` below -45 and
   above 60, and a dew point below -45 (`T = 20`, `RH = 0.1`).
6. The raw message stored for a state message carries no derived keys.
7. An alert rule on `dew_point` evaluates on derived values.
8. The backfill migration inserts derived readings for stored pairs, inserts derived rollup
   rows for hours before the watermark, leaves other properties' rollup rows unchanged, skips
   a derived property the device reports itself, and its downgrade removes exactly what it
   added. This holds on SQLite, PostgreSQL and TimescaleDB: the migration's tests live in
   `app/tests/test_derived_backfill.py`, which joins the file list of CI's `storage-postgres`
   job and of AGENTS.md's local Postgres run.
9. The device page shows one derived chart after humidity, opening on dew point; the toggle
   switches it to absolute humidity and back, with `aria-pressed` on the chosen button.
10. Dew point charts and values convert with the °F setting; absolute humidity does not.
11. Dashboard cards show no derived property.
12. `docs/api/openapi.json` is regenerated; `CHANGELOG.md` has a line under Unreleased;
    `docs/architecture.md`'s decision table lists ADR-0019.

### Out of scope

- Other derived quantities (heat index, VPD, wet bulb), and any configuration of derivation.
- Remembering the toggle's choice across page loads or devices.
- Derived values on location panels or dashboard cards.
- Recomputing stored derived values if the formula changes.
- Devices without a catalog entry.

### Deferred

None yet.

### Assumptions

- Property keys `dew_point` and `absolute_humidity`, matching Zigbee2MQTT's naming style, so a
  device that reports `dew_point` itself is detected by its key.
- Inputs gated on unit `°C` and `%`; Zigbee2MQTT reports temperature in °C.
- Magnus with Sonntag constants (17.62, 243.12), valid −45 to 60 °C; inputs outside that range
  are refused rather than extrapolated.
- `RH` of exactly 0 is refused (dew point is undefined there); 100 is accepted.
- Stored values rounded to 2 decimals.
- The toggle resets to dew point on each page load.
- The two derived properties share one chart only when both are derived; a native `dew_point`
  is shown on its own, like any reported property.
- The backfill is an Alembic migration with its own copy of the formula, because a migration
  must keep the behavior it had when it was written.
- PR #75 adds migration `0005_panels`; whichever of the two merges second takes the next
  revision number and chains onto the other.

## Threat model

Device payloads are controlled by whoever can publish to the broker or pair a device. What
crosses the boundary here is two numbers per message, already parsed as JSON by ingest.

- Python's `json.loads` accepts `NaN` and `Infinity`; a non-finite input must not produce a
  stored derived value (criterion 5).
- An input outside the formula's range must not produce a derived value (criterion 5).
- Derivation adds no new input path, endpoint or permission.
- CI already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
  (gitleaks); this change adds no dependency.
