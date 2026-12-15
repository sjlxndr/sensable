# Spec: the temperature unit and retention move into zbui

Status: implemented (PR #181).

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
2. **The switch.** `GET /api/v1/site/units-retention/import` (admin) answers what the switch
   would copy, `{"units": {"temperature"}, "retention": {"raw_messages", "readings"}}`, the
   values in force, durations in `fmt_duration`'s form (`30d`), and writes nothing. `POST` to
   the same path stores them and marks the area switched in one transaction with one audit row
   (`units_retention.import`, the copied values as detail), publishes `site`, and answers the
   copied values. Both answer 409 once switched. The `POST` takes the lock `PATCH
   /site/settings` takes, so of two concurrent switches one answers 409.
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
   `{"value": ...}`, and for a retention key also `"was"`, the value it replaced), in the
   transaction that stores the values, and the change publishes `site` once. `{}` for either
   changes nothing and writes no row.
   * `temperature`: `celsius` or `fahrenheit`.
   * `raw_messages`: a duration (`parse_duration`'s forms: `36h`, `30d`) from 1 day to 3650 days.
   * `readings`: a duration from 2 days to 3650 days. Charts of the last two days or less draw
     raw readings (`route.py` in the chart kind), and the bound keeps the shortest presets raw;
     a longer window reaching past the period falls back to hourly averages
     ([pruned-raw-window.md](pruned-raw-window.md)).
   * Neither may be null, and no other key is taken. A body holding `units` or `retention`, even
     `{}`, counts as holding it for the 409.
   * The file's `Retention` keeps its validation as it is, so no install that loads today stops
     loading. The switch copies the file's values as they are, as the other switches do, and
     `PATCH` checks only the keys it is sent: a copied value outside the bounds (`12h`) stays in
     force until changed, and sending it back unchanged answers 422.
6. **What would be deleted.** `GET
   /api/v1/site/units-retention/impact?raw_messages=<d>&readings=<d>` (admin) answers, for the
   durations given (each optional, defaulting to the value in force), `{"raw_messages": n,
   "readings": n}`: how many raw messages are older than now minus `raw_messages`, and how many
   readings the next prune would delete (older than now minus `readings` and already rolled up,
   as `Storage.prune` decides; none while nothing has been rolled up). Rows already past the
   period in force and not yet pruned are counted too. It writes nothing. Each duration given is
   validated as in Behavior 5 (422, an empty value included); other query parameters are
   ignored, as on every route.
7. **Effects.** Every reader takes the value in force at the time it reads, with no restart:
   `GET /site`'s `units`, the push renderer's fallback unit (`Notifier` reads it through a
   callable, as it reads the user defaults), and the maintenance prune, whose next run (within
   10 minutes) uses the new retention. One pass of `_maintenance`'s loop is a function of its
   own, `maintain_once(s)`, which tests call: it rolls up, then prunes with the retention in
   force. The loop keeps its `try`/`except` and its 10-minute sleep around it.
8. **The UI.** The Admin page's Site section gains a "Units and retention" group, after
   "Name and time zone".
   * Before the switch it shows the unit and both periods in force and says they come from
     `config/zbui.yaml`, with "Manage units and retention in zbui". That opens a confirmation
     listing the values to be copied and saying the switch is one-way.
   * After it: a Temperature list (Celsius, Fahrenheit), and Raw messages and Readings as a
     number of days, with **Save**. Users who chose their own unit keep it; the list's help says
     so.
   * **Save** sends only the fields the admin edited, and checks a period's bounds only once it
     is edited, so an untouched copied value outside them (`12h`) never blocks saving the unit.
     A period in force that is not a whole number of days (`36h`) shows its days rounded down
     and is sent only if edited, as whole days.
   * Saving a period shorter than the one in force (compared as durations, not as the days
     shown) first asks for confirmation, from `GET .../impact` with the values being saved. It
     names the counts, then, only when readings shorten, what goes with them: "This deletes
     about 1,234 raw messages and 56,789 readings within 10 minutes. Readings older than 90
     days are gone: charts further back show hourly averages, and appliance cycles before then
     show nothing. It cannot be undone." When only raw messages
     shorten it reads "This deletes about 1,234 raw messages within 10 minutes. It cannot be
     undone." **Delete and save** saves; Cancel keeps the form as typed. A save that shortens
     nothing, or only changes the unit, asks nothing.
   * Refusals, the save announcement and kept edits across a `site` reload work as in the
     section's other groups (site-settings.md, Behavior 8).

## Threat model

**What crosses the boundary:** requests from signed-in browsers to the new routes and to
`PATCH /site/settings`.

**Accepted (ADR-0018, C4):** an admin session can shorten retention, which deletes stored data
at the next prune; before this change that took host access to `config/zbui.yaml`. What limits
it: the bounds of Behavior 5 on any value set through `PATCH` (readings kept at least 2 days),
hourly rollups never deleted, the confirmation naming the counts and what goes empty, and the
audit row with who made the change and the value it replaced. An admin session can also change
every user's default unit, which no one's own preference loses to.

**Refused:**

1. A viewer or operator calling the import routes or the impact route: 403, nothing written.
2. The `POST` import failing the existing CSRF check: 403, nothing written.
3. The `POST` import after the switch, and a `PATCH` holding `units` or `retention` before it:
   409, nothing written.
4. A temperature other than the two; a duration that does not parse, or is outside its
   bounds; null; a value that is not a string; another key: 422, nothing written. Likewise a
   duration in the impact route's query.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

Criteria 1 to 6 are tests, and each fails before the change except where it pins behavior that
already holds (no warning for a file with neither section; an invalid body answering 422).

1. Before the switch, `GET /site/settings` and the import preview answer the file's values,
   `units_retention_source` is `"config"`, and `GET /site` answers the file's unit.
2. The switch stores the three values, writes one `units_retention.import` row, publishes
   `site`; from then the source is `"database"`; a second switch answers 409; of two concurrent
   switches one answers 409 with one row written.
3. After the switch a changed file no longer changes the values across a restart, and the
   warning of Behavior 3 is logged; none is logged for a file with neither section.
4. `PATCH` changes each key with one audit row per changed key and none for an unchanged one,
   publishes `site` once; a retention row carries `was`; `{}` for either writes nothing;
   `GET /site`'s unit, a push notification's rendered unit for a user with no unit of their
   own, and the durations `maintain_once` passes to `prune` follow with no restart; the
   `PATCH`ed values, not a different file's, are in force after a restart.
5. Each refusal of the Threat model, with a test that fails when the refusing check is removed;
   the bounds' edges through the API (1 day and 2 days accepted, 23 hours and 47 hours
   refused, 3650 days accepted and 3651 refused); an invalid body before the switch answers 422,
   not 409; the switch copies a file's `12h` as it is.
6. The impact route counts raw messages and readings as `prune` would delete them, with
   readings newer than the rollup watermark left out and none counted while no watermark is
   set, and writes nothing.
7. The group: the switch and its confirmation; the fields after it; the deletion confirmation
   with the counts when a period shortens, none when nothing shortens; Cancel keeps the form;
   refusal, kept edits and the announcement; an untouched `36h` is not sent when the unit is
   saved. Component tests.
8. e2e: an admin switches the area, changes the unit to Fahrenheit and a user with no unit of
   their own sees °F; shortening readings shows the confirmation with counts, and Cancel
   leaves it unsaved. With a screenshot. The test runs before the tests named `_last` and sets
   the unit back; the area stays switched for the rest of the run, which reads units from
   `GET /site`.
9. Docs: CHANGELOG, README, `config/zbui.example.yaml`, `config/zbui.schema.json`,
   `docs/architecture.md`, the plan's S3 and S6 rows, `docs/api/openapi.json`, and this spec's
   Status.

## Out of scope

* The hourly rollups' retention: kept forever, as today.
* Units other than temperature (U3).
* A per-device or per-property retention.
* Pruning at once on save; the next maintenance run does it.

## Deferred

* A chart window of two days or less further back than the readings period draws nothing,
  where an hourly fallback could draw averages:
  [#171](https://github.com/sjlxndr/sensable/issues/171), done in
  [pruned-raw-window.md](pruned-raw-window.md).
* `Storage.prune` deletes everything past the cutoff in one transaction, so a large shortening
  holds SQLite's write lock, or runs one long transaction over TimescaleDB's compressed
  chunks, as it does today for a shortening in the file. Pruning in batches:
  [#172](https://github.com/sjlxndr/zbui/issues/172), done in
  [prune-in-batches.md](prune-in-batches.md).

## Assumptions

* The values live in the `kv` table, a `units` row and a `retention` row (the keys `PATCH`
  takes, as `site` is stored) and a `units_retention.source` row. No migration.
* The `SiteSettings` service holds the area with the name and time zone, behind its one lock.
* Durations are stored and answered in `fmt_duration`'s form; the UI edits whole days.
* The confirmation is the UI's, as the features area's confirmations are; the API does not
  demand a confirmation flag.
* Bounds of 1 and 2 days to 3650 days, for `PATCH` only; the live install's `30d` and `365d`
  pass.
* An install with the example's `units` and `retention` sections logs Behavior 3's warning at
  every start after the switch until they are removed, as with the other areas.
* Implemented specs that describe the site unit as file-only (site-settings.md, user-prefs.md)
  are left as written.
* This branch is stacked on #167 (`feature/site-area`), whose `SiteSettings` changes it extends.
