# Spec: the temperature unit and retention move into zbui

Status: draft.

**Audience:** whoever implements or reviews items S3 and S6 of
[the configurability plan](../plans/configurability.md) (ADR-0018 phase 3). It says what moves,
how, what the API refuses, and what an admin sees before data is deleted.

**Where the constraints conflict:**

* C4 against the goal's "a change takes effect without a restart": a shorter retention takes
  effect at the next prune, which deletes data for good. The confirmation is what reconciles
  them; it names what will be deleted before anything is saved.
* C5 (the file is the record of the config) against moving retention out of it. ADR-0018
  accepted that trade for every area; this spec follows it.
* The plan's goal says the UI shows controls, not explanations of where settings lived. Before
  the switch the group says the values come from `config/zbui.yaml`, as the other switched
  groups do; after it, only the controls.

## Problem

1. **S3.** `units.temperature` in `config/zbui.yaml` (`Units` in `app/src/zbui/config.py`) is the
   site's display unit, which a user's own unit preference overrides. `GET /api/v1/site` answers
   it (`get_site` in `app/src/zbui/api/routes.py`, `s.cfg.units.temperature`), the web reads it
   (`unit` in `web/src/lib/state.svelte.ts`, and the "Site default" option in
   `web/src/routes/Settings.svelte`), and push notifications render values in it
   (`Notifier` in `app/src/zbui/push.py`, `self.cfg.units.temperature`).
2. **S6.** `retention.raw_messages` and `retention.readings` (`Retention` in the same file) set
   how long raw payloads and full-resolution readings are kept. `_maintenance` in
   `app/src/zbui/api/app.py` prunes with them every 10 minutes (`Storage.prune`); readings are
   pruned only once rolled up, and hourly rollups are kept forever. The UI shows neither.
3. Each takes a file edit and `./zbui up`.

## Behavior

1. **The `units_retention` area.** The temperature unit and both retention periods are one
   area with one one-way switch from the file to zbui's database, as ADR-0018's phase 3
   groups them. Until the switch they come from `config/zbui.yaml` as today; after it the
   database sets all three and the file does not.
2. **The switch.** `GET /api/v1/site/units-retention/import` answers what the switch would copy,
   `{"units": {"temperature"}, "retention": {"raw_messages", "readings"}}`, the values in force,
   durations in `fmt_duration`'s form (`30d`), and writes nothing. `POST` to the same path
   stores them and marks the area switched in one transaction with one audit row
   (`units_retention.import`, the copied values as detail), publishes `site`, and answers the
   copied values. Both answer 409 once switched. The `POST` takes the lock `PATCH /site/settings`
   takes, so of two concurrent switches one answers 409.
3. **After the switch the file is ignored.** At start, the app logs a warning when
   `config/zbui.yaml` holds a `units` or `retention` section, naming what it ignores.
4. **Reading.** `GET /api/v1/site/settings` gains `units: {temperature}`,
   `retention: {raw_messages, readings}` and `units_retention_source` (`"config"` or
   `"database"`). `GET /api/v1/site` answers `units` as today, now the value in force.
5. **Changing.** `PATCH /api/v1/site/settings` takes `units` with `temperature`, and `retention`
   with either or both of `raw_messages` and `readings`. Before the switch a body holding either
   answers 409 and writes nothing, the other keys included; an invalid body answers 422 first.
   After it, each changed key writes one audit row (`site_settings.update`, target
   `units.temperature`, `retention.raw_messages` or `retention.readings`, detail
   `{"value": ...}`), in the transaction that stores the values, and the change publishes `site`
   once.
   * `temperature`: `celsius` or `fahrenheit`.
   * `raw_messages`: a duration (`parse_duration`'s forms: `36h`, `30d`) from 1 day to 3650 days.
   * `readings`: a duration from 2 days to 3650 days. Charts of two days or less draw raw
     readings (`route.py` in the chart kind), so less would leave them empty.
   * Neither may be null, and no other key is taken. A body holding `units` or `retention`, even
     `{}`, counts as holding it for the 409.
   * The file's `Retention` takes the same bounds, so the switch never copies a value `PATCH`
     would refuse; a file outside them fails `./zbui check` and the app's start.
6. **What would be deleted.** `GET /api/v1/site/retention/impact?raw_messages=<d>&readings=<d>`
   (admin) answers, for the durations given (each optional, defaulting to the value in force),
   `{"raw_messages": n, "readings": n}`: how many raw messages are older than now minus
   `raw_messages`, and how many readings the next prune would delete (older than now minus
   `readings` and already rolled up, as `Storage.prune` decides). It writes nothing. Durations
   are validated as in Behavior 5 (422).
7. **Effects.** Every reader takes the value in force at the time it reads, with no restart:
   `GET /site`'s `units`, the push renderer's fallback unit, and `_maintenance`'s prune, whose
   next run (within 10 minutes) uses the new retention.
8. **The UI.** The Admin page's Site section gains a "Units and retention" group, after
   "Name and time zone".
   * Before the switch it shows the unit and both periods in force and says they come from
     `config/zbui.yaml`, with "Manage units and retention in zbui". That opens a confirmation
     listing the values to be copied and saying the switch is one-way.
   * After it: a Temperature list (Celsius, Fahrenheit), and Raw messages and Readings as a
     number of days, with **Save**. Users who chose their own unit keep it; the list's help says
     so.
   * Saving a shorter period for either first asks for confirmation, from `GET .../impact` with
     the values being saved: "This deletes 1,234 raw messages and 56,789 readings within 10
     minutes. Hourly averages are kept. It cannot be undone." **Delete and save** saves; Cancel
     keeps the form as typed. A save that shortens nothing, or only changes the unit, asks
     nothing.
   * Refusals, the save announcement and kept edits across a `site` reload work as in the
     section's other groups (site-settings.md, Behavior 8). A period that is not a whole number
     of days in force shows its days rounded down, and saving writes whole days.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to the new routes and to
`PATCH /site/settings`.

**Accepted (ADR-0018, C4):** an admin session can shorten retention, which deletes stored data
at the next prune; before this change that took host access to `config/zbui.yaml`. What limits
it: the bounds of Behavior 5 (readings kept at least 2 days, hourly rollups never deleted), the
confirmation naming the counts, and the audit row with who made the change. An admin session
can also change every user's default unit, which no one's own preference loses to.

**Refused:**

1. A viewer or operator calling the import routes or the impact route: 403, nothing written.
2. The `POST` import failing the existing CSRF check: 403, nothing written.
3. The `POST` import after the switch, and a `PATCH` holding `units` or `retention` before it:
   409, nothing written.
4. A temperature other than the two; a duration that does not parse, or is outside its
   bounds; null; a value that is not a string; another key: 422, nothing written. Likewise for
   the impact route's query.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

Criteria 1 to 6 are tests that fail before the change.

1. Before the switch, `GET /site/settings` and the import preview answer the file's values,
   `units_retention_source` is `"config"`, and `GET /site` answers the file's unit.
2. The switch stores the three values, writes one `units_retention.import` row, publishes
   `site`; from then the source is `"database"`; a second switch answers 409; of two concurrent
   switches one answers 409 with one row written.
3. After the switch a changed file no longer changes the values across a restart, and the
   warning of Behavior 3 is logged; none is logged for a file with neither section.
4. `PATCH` changes each key with one audit row per changed key and none for an unchanged one,
   publishes `site` once; `GET /site`'s unit, a push notification's rendered unit for a user
   with no unit of their own, and the next `prune` call's durations follow with no restart.
5. Each refusal of the Threat model, with a test that fails when the refusing check is removed;
   the bounds' edges (1 day and 2 days accepted, 23 hours and 47 hours refused, 3650 days
   accepted and 3651 refused) for both the API and the file.
6. The impact route counts raw messages and readings as `prune` would delete them, including
   readings newer than the rollup watermark left out, and writes nothing.
7. The group: the switch and its confirmation; the fields after it; the deletion confirmation
   with the counts when a period shortens, none when nothing shortens; Cancel keeps the form;
   refusal, kept edits and the announcement. Component tests.
8. e2e: an admin switches the area, changes the unit to Fahrenheit and a user with no unit of
   their own sees °F; shortening readings shows the confirmation with counts. With a
   screenshot. The test sets everything back.
9. Docs: CHANGELOG, README, `config/zbui.example.yaml`, `config/zbui.schema.json`,
   `docs/architecture.md`, the plan's S3 and S6 rows, `docs/api/openapi.json`, and this spec's
   Status.

## Out of scope

* The hourly rollups' retention: kept forever, as today.
* Units other than temperature (U3).
* A per-device or per-property retention.
* Pruning at once on save; the next maintenance run does it.

## Assumptions

* The values live in the `kv` table, one `units_retention` row and a `units_retention.source`
  row. No migration.
* The `SiteSettings` service holds the area with the name and time zone, behind its one lock.
* Durations are stored and answered in `fmt_duration`'s form; the UI edits whole days.
* The confirmation is the UI's, as the features area's confirmations are; the API does not
  demand a confirmation flag.
* Bounds of 1 and 2 days to 3650 days; the live install's `30d` and `365d` pass.
* This branch is stacked on #167 (`feature/site-area`), whose `SiteSettings` changes it extends.
