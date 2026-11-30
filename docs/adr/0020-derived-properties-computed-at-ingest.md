---
status: accepted
date: 2026-11-29
---

# Derived properties are computed at ingest and stored as readings

## Context and Problem Statement

The owner wants a dew point chart, switchable to absolute humidity, on every device that
reports temperature and humidity (`docs/specs/derived-humidity.md`). Neither value is in the
SNZB-02WD's payload, or most others; zbui has to derive it from the two it is given.

Readings are stored one property at a time. Full-resolution readings are kept for
`retention.readings` (365 days by default), and hourly rollups (min, max, sum and count) are kept
forever; the 7-day, 30-day and 1-year charts draw from the rollups. Dew point is not linear in
its inputs, so it cannot be computed from hourly averages of temperature and humidity, nor its
hourly min and max from theirs.

## Considered Options

* Compute at ingest and store the result as readings of its own property
* Compute on read, pairing stored temperature and humidity readings per request

## Decision Outcome

Chosen option: "Compute at ingest and store the result as readings of its own property"
(owner, 2026-11-29).

* A derived property is a `PropertySpec` the registry adds to a device in memory, marked
  `derived` and never written to `devices.properties`. Ingest computes its value from the same
  message's inputs and stores it as an ordinary reading, so the readings endpoint, hourly
  rollups, retention, live chart updates and alert rules treat it like any reported property.
* History from before the change is filled in once, by a migration that pairs stored readings.
* zbui never derives a property a device already reports itself.

### Consequences

* Good: charts, rollups, retention and alerts work on derived values unchanged, and long ranges
  cost no more than they do for a reported property. A view that should leave derived values
  out, such as dashboard cards, filters on `derived`.
* Good: values stay exact for as long as rollups are kept, past the raw retention window.
* Bad: more rows, one per derived property per message.
* Bad: a change to a formula applies only to new readings, unless a migration recomputes the
  old ones.
* Neutral: refines the property layer of ADR-0014. Derivation is not a panel: it applies to
  every device that has the inputs, with no configuration.

## Pros and Cons of the Options

### Compute at ingest

* Good: reuses storage, rollups, the chart and alerts as they are.
* Bad: storage growth and a one-time backfill.

### Compute on read

* Good: nothing extra stored; a formula change applies to all history at once.
* Bad: a 1-year chart reads a year of raw rows for two properties on every view.
* Bad: past the raw retention window only hourly averages remain, which give the wrong value.
* Bad: hourly min and max need aggregation code of their own.
