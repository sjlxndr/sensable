# Spec: scheduled events, and automation sends that keep trying

Status: implemented (PR #316) (issue #315; fixes #193); Behavior 12 amended (PR #323).

Builds on [automations.md](automations.md). Amends it (an output takes events beside its rules,
and Behavior 3's one try per report becomes the back-off below),
[automations-by-location.md](automations-by-location.md) (an output with only events is listed)
and [site-area.md](site-area.md) (the site gains an optional location). Implements
[ADR-0034](../adr/0034-scheduled-events-and-sends-that-keep-trying.md). The alert for a device
that does not follow is #317, built on what this exposes (Behavior 10).

Amended by [site-location-from-browser.md](site-location-from-browser.md): Site settings offers the
browser's location to fill in the latitude and longitude (#318).

## Requirements as stated by the owner

* "I want to set different types of state rules. For example there's no way to simply schedule
  events that I can see. If I want a light to turn on or off at a certain time I don't see a way
  to do it. A nice bonus would be to do events at sunrise/sunset (predicated on optionally
  specifying location)" (2026-12-14).
* Asked whether a scheduled rule fires once at its time or holds the output for a period, the
  owner chose **once** (2026-12-14): an event such as "at 7:00 pm, turn on", where a hand
  switch stands until the next event.
* "It should be state aware though meaning that if an on/off command is sent but not honored it
  should be sent again, maybe with an alert if it fails a certain number of times or for a
  certain period of time" (2026-12-14).
* Asked whether that covers only events or every automation send, the owner chose **every
  send** (2026-12-14), which fixes #193 here.
* On Add rules opening the form with a rule already in it: "Neither should show at this point
  without clicking their respective buttons. Just the higher level conditions plus the buttons"
  (2026-12-15).

## Audience

The owner, who schedules lights and reads why a device did not follow; whoever builds it; the
gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* Rules act while their condition holds ([automations.md](automations.md), decision 1); an
  event acts once. An output can have both. A holding rule, a quiet sensor's fallback and the
  winner come first: an event's value is wanted only while none of them asks for anything, and
  stays wanted until it is dropped (Behavior 7). A heater with "on below 10 °C" and
  "off at 11:00 pm" stays on while it is cold and goes off once the rule stops holding.
* A hand switch pauses an output's rules ([automations.md](automations.md), decision 2), and the
  owner wants a hand switch to stand until the next event. Both hold: the hand switch pauses the
  rules and drops the event's value; the next event ends the pause, as an app command does
  (decision 4 there).
* "Sent again" against [automations.md](automations.md) Behavior 3, which tries once per wanted
  value until the device reports, and #193, where a device that reports often but ignores `/set`
  gets a new try every 45 s. One policy replaces both: tries on a back-off, whatever the device
  reports (Behavior 9).
* "An alert if it fails ... for a certain period": the alert is #317, split out at the spec gate
  to keep this change reviewable. This change records when an output started trying and how many
  tries it has made (Behavior 10), which the device page shows and the alert will read.
* "Optionally specifying location": sunrise and sunset need a latitude and longitude, which the
  site does not have. They are optional site settings; a sunrise or sunset event has no
  occurrence without them (Behavior 2).

## Decisions

1. An event sets its output once, at its time, not for a period (owner, 2026-12-14). Rejected: a
   window that holds the output (a hand switch would be undone after the pause, and "off at
   11:00 pm" needs a second window).
2. Every automation send keeps trying on one back-off until the device follows or the output
   stops wanting the value (owner, 2026-12-14). Rejected: events only (two retry behaviors in one
   engine, #193 left open).

## Terms

* **Event**: one of an output's scheduled actions: a `set` (on or off), an `at` (`time`,
  `sunrise` or `sunset`), a `time` (`HH:MM`, for `time`), an `offset` in minutes (for `sunrise`
  and `sunset`; negative is before) and the `days` of the week it occurs on.
* **Occurrence**: one instant an event happens. For each local calendar date in the site's time
  zone that is one of its days: its time on that date, or the sunrise or sunset computed for that
  date at the site's location, plus its offset. The date owns the occurrence wherever the instant
  falls.
* **Scheduled value**: the value, and the instant, of the occurrence that last set it, while it is
  still wanted (Behavior 7).
* **Quiet**: as in [automations.md](automations.md) (Terms): removed, offline, stale, or not
  reported since one of those.
* **Following**: the output's device reports the output's wanted value in a real report, or, while
  the device is not quiet, its stored value already is the wanted value.
* **Try**: one tracked command (`CommandTracker.record`), with the tracker's own resends; a publish
  that fails is a try that ended at once.
* **Schedule basis**: the site's time zone, latitude and longitude.

## Behavior

### The site's location

1. The site gains `latitude` (-90 to 90) and `longitude` (-180 to 180), both optional, both set
   or neither. They belong to the site area with the name and time zone and move with it
   ([site-area.md](site-area.md)): the file's `site:` sets them until an admin moves the area into
   Sensable, which copies them.
   * Stored, they are one settings row of their own, key `site.location`, value `{"latitude",
     "longitude"}`, and no row when unset. The stored `site` value keeps only the name and time
     zone, so a color without this change reads it as before.
   * `GET /site/settings` carries them in `site`, and `GET /site/import` and `POST /site/import`
     answer them beside the name and time zone; `null` when unset.
   * `PATCH /site/settings` takes them in `site` once the area is in Sensable (409 before, as for
     the name), as numbers, or both `null` to clear them. Both-or-neither is judged on the values
     the `PATCH` would leave in force, so a body changing one coordinate of a site that has both is
     accepted. Each changed key writes one audit row as the name and time zone do
     (`site_settings.update`, target `site.latitude` or `site.longitude`, detail `{"value":
     ...}`).
   * `GET /site`, which every signed-in user reads, answers only `has_location`, a boolean.
   * The Administration page's Site section shows them in its group, renamed "Name, time zone and
     location", as Latitude and Longitude, with a note that sunrise and sunset events need them.
     Every string in `SiteSettings.svelte` that says "name and time zone" says "name, time zone and
     location" instead: the switch and its dialog ("Manage name and time zone in <app name>"), the
     save button, and both statuses ("... managed in <app name> now." and "Name and time zone
     saved."); the dialog lists the location.
2. Sunrise and sunset are computed with the NOAA solar position equations
   (`app/src/sensable/sun.py`, no new dependency), as the instant the sun's center is 0.833°
   below the horizon. A date with no sunrise or no sunset at that location, the poles included,
   has no occurrence of that event, and the computation never raises for a latitude in range.
   While the site has no location, sunrise and sunset events have no occurrences; they can be
   saved and kept, and the device page says so beside each (Behavior 15).
3. The schedule basis in force is stored (settings key `schedule.basis`). Whenever it differs from
   the stored one, at a `PATCH` and at startup (after a file edit), every output's
   `events_through` becomes that time, the new basis is stored, and every output is evaluated
   again, so a change makes no occurrence act that the new basis puts in the past and every page
   gets the new `next`. With no stored basis (the first start with this change) the basis is
   stored and nothing else happens; an output whose `events_through` is null (every output then)
   takes its value from the startup time.

### Events

4. `AutomationIn` gains `events`, required: 0 to 20 events. `rules` may now be empty; an output
   needs at least one rule or one event (422). An event is `{"set", "at", "time", "offset",
   "days"}`: `set` is `on` or `off`; `at` is `time`, `sunrise` or `sunset`; `time` is `HH:MM` (00:00
   to 23:59), required for `at: time` and refused otherwise; `offset` is an integer from -180 to
   180, default 0, refused for `at: time` unless 0; `days` is a non-empty list of distinct `mon` to
   `sun`, default all seven; an unknown field is refused (422), as for rules. `time: null` counts as
   absent, so an event read from `GET` can be sent back. Events get new ids on every save, as rules
   do. `AutomationOut` gains `events`, each with its `id`, in position order; `scheduled`,
   `{"value", "at"}` or `null`; and `next`, the output's next occurrence after now, `{"value",
   "at"}`, or `null` when it has none within 8 days; `next` is worked out when occurrences are taken
   (Behavior 6) and on a basis change (Behavior 3), and kept, not in report handling; it is answered
   while device control is off too. `DELETE` deletes the output's event rows explicitly, as it does
   its rules.
5. Times are in the site's time zone (`site.timezone`). A local time that does not exist on a date
   (skipped when clocks go forward) occurs later by the length of the shift, Python's `zoneinfo`
   reading with `fold=0`: 02:30 in America/Chicago on 2026-03-08 occurs at 03:30 CDT. One that
   occurs twice (repeated when clocks go back) occurs at the first.
6. **Taking.** Each output stores `events_through`, the instant up to which its occurrences have
   been taken. Taking happens on each tick, at startup and at the start of a save, and only then,
   under the output's lock: of the occurrences in (`events_through`, now], looking back no more than
   7 days, the latest (by instant, then by event position) becomes the scheduled value, and it ends
   the output's pause, if any, as an app command does. `events_through` becomes now. The scheduled
   value and `events_through` are stored with an `automation.event` audit row (actor `sensable`,
   detail `{"property", "value", "at", "ended_pause"}`) in one transaction. Occurrences missed while
   Sensable was down are taken this way at startup: only the latest acts. While device control is
   off, taking moves `events_through` past the occurrences and stores it, and works out `next`, and
   nothing else happens: no scheduled value, no audit row. A save first takes what is due under the
   output's old events, then stores the new ones with `events_through` set to the save's time, so an
   event added for a time already past today first occurs tomorrow.
7. **Dropping.** The scheduled value stays wanted until:
   * the device reports the scheduled value, or is not quiet with it as its stored value, whether
     or not a rule outranks it then (this is not Following, which compares the wanted value);
   * a hand switch, which also starts the pause, as before;
   * an app command for the property through the command route, which also ends any pause, as
     before;
   * the next occurrence, which replaces it;
   * a save that leaves the output no events, or a delete;
   * device control turning off.

   Every drop is decided in memory and written by one path, as a hand switch's pause is: the
   output is marked, the write (`scheduled` set to null) happens last in the handling of what
   caused it, and again at the next tick if it failed. After a restart a scheduled value still
   stored is wanted again.
8. The output's **wanted** value ([automations.md](automations.md), Behavior 2) gains one step,
   after the winner and before "none":
   1. none while device control is off, or while the output is paused;
   2. the fallback while any rule reads a quiet sensor;
   3. the value its holding rules ask for, when they agree;
   4. the winner, when they disagree;
   5. the scheduled value, when there is one;
   6. none.

   The status gains reason `event`. The scheduled value is the schedule's state: after an "on at
   7:00 pm" with no "off" event it is on until it is dropped (Behavior 7), so a rule that held all
   night and stops at 6:00 am lets it be sent then.

### Sending

9. **Tries.** Evaluation sends as [automations.md](automations.md) Behavior 3 says, with `reason`
   `"event"` for an `event` status, except for when it tries again. `out.tried`, cleared by every
   real report, goes; the output keeps instead the value of its last try, the try's start, and a
   back-off step. A try starts when the output wants a value its device does not follow, the
   device is neither quiet nor hidden, its transport is connected, no tracked command for the
   property is pending (the pending command always wins), and either:
   * the value differs from the last try's value, or the device has followed since that try: the
     step goes back to the first, and the try starts at once; or
   * the value is the last try's value, that try has ended (applied, not confirmed or replaced),
     and the step's wait since it started has passed: 1, 2, 4, 8, 16, then 30 minutes, the 30
     repeating; each such try moves to the next step.

   A report from the device does not bring a try sooner, and neither does the wanted value going
   to none and back to the same value. The step goes back to the first at the device's first
   report after being quiet and at startup, and a save clears the last try, so the next try
   starts at once. Each try writes one `automation.set` row, so a device
   that never follows adds about 50 a day.
10. The output keeps, in memory, `trying_since`, when the first of the tries for its current wanted
    value started, and `tries`, their count. Both clear when the device follows, the wanted value
    changes or becomes none, or the output is saved or deleted; they stay while the device is
    quiet, since it has still not followed. `AutomationStatusOut` gains them.
11. The engine publishes `automation` for the output when its status, pause, scheduled value,
    `next`, `trying_since` or `tries` changes, as it does today for status and pause.

### Device page

12. The Automation rules form gains an **Events** list after the rules, with Add an event and Remove
    event, each event a fieldset: Turn (On, Off), At (A time, Sunrise, Sunset), a time field for A
    time, read in the site's time zone, "Offset (minutes, before is negative)" for Sunrise and
    Sunset, and seven day checkboxes, all checked for a new event. While the site has no location
    (`has_location`), Sunrise and Sunset cannot be chosen for a new event, with a note naming the
    Site settings; an event saved with one keeps it. Add rules opens the form with no rule and no
    event: the output's settings, Add a rule and Add an event (amended 2026-12-15, superseding one
    rule "as before"); Save with neither sends nothing and says "Add a rule or an event to save."
    until a rule or event is added or the form is canceled. Edit rules on an output with events and
    no rules opens it with none. Save sends `rules` and `events`. Remove all asks "Remove every rule
    and event for <property>?". Beside the control, the note of [automations.md](automations.md),
    Behavior 19, reads "Scheduled events control this; a change here lasts until the next event."
    for an output with only events, and "Automation rules and events control this; a change here
    lasts until a rule holds or the next event." for one with both.
13. The fields meet WCAG 2.2 AA as the rest of the form does: each has a label, each event is a
    fieldset with a legend ("Event 1") and its day checkboxes a fieldset with the legend "Days", and
    the note on Sunrise and Sunset is tied to the field with `aria-describedby`.

### Sentences

14. Times read in the viewer's clock preference, as the rule sentences do. Events read as
    sentences after the rules: "On at 7:00 PM", "Off at sunset", "On 30 min before sunrise", "Off
    15 min after sunset, weekdays" (Monday to Friday), "On at 6:30 AM, Sat and Sun", "On at 7:00
    PM, Mon, Wed and Fri" (any other set of days, by short name in week order, the last joined
    with "and").
15. A sunrise or sunset event while the site has no location adds "(needs the site's location)".
16. The status sentence for `event` is "On: scheduled at 7:00 PM since 7:05 PM", from `scheduled`'s
    `at` and the status's start. While `trying_since` is set, any status sentence adds ", not
    followed since 7:02 PM". An idle output with events and no rules reads "Waiting for the next
    event" rather than "No rule holds". A line under the status reads "Next: off at 11:00 PM" from
    `next`, with the day when it is not today ("Next: on Tue at 7:00 PM"). The line naming the
    winner, the fallback and the pause shows only while the output has rules; `PUT` still takes
    `winner` and `fallback` for an output with only events, and the form keeps their fields.
17. These are in the shared summary, so a location's page shows them too
    ([automations-by-location.md](automations-by-location.md)), where an output is a property with
    rules or events and a device with only events shows the section.

### Containment

18. Each output's evaluation in a tick is its own: an exception in one is logged and the tick goes
    on to the next output. Taking happens only in a tick, at startup and in a save (Behavior 6), and
    `next` is worked out only then and on a basis change (Behavior 3), so report handling never
    computes an occurrence.

## Storage

Migration `0021_automation_events`, which only adds (expand-contract, ADR-0032):

* `automation_events`: `id` (never reused), `device_id` and `property` of the output (foreign
  key, cascade), `position`, `at`, `time` (nullable), `offset`, `days` (comma-separated), `set`.
* `automation_outputs.events_through`, `automation_outputs.scheduled` (`on` or `off`) and
  `automation_outputs.scheduled_at`, all nullable.

Settings rows `site.location` and `schedule.basis` (Behaviors 1 and 3). Tries, `trying_since` and
the back-off live in memory. A delete removes the output's event rows itself, since SQLite here
does not enforce cascades.

## Scope

### In scope

Acceptance criteria. Backend tests extend `app/tests/test_automations.py` (already on the
TimescaleDB list) with the same drivers; the sun math has `app/tests/test_sun.py`. Web tests sit
beside their component.

1. Sun: sunrise and sunset for known places and dates within 2 minutes of published NOAA values
   (Chicago on 2026-06-21 and 2026-12-21, Sydney on 2026-06-21, whose local date differs from the
   UTC date at sunrise); a polar day, a polar night and latitudes ±90 have none and raise nothing.
2. Occurrences: a time event occurs at its time on its days only; a sun event at sunrise or sunset
   plus its offset, owned by its local date when the offset crosses midnight; 02:30 on 2026-03-08
   in America/Chicago occurs at 03:30 CDT, and the repeated hour at the first; `next` gives the
   next one, and `null` for a sun event while the site has no location.
3. Taking: a tick at or after an occurrence sets the scheduled value once and stores it with
   `events_through` and an `automation.event` row; a later tick sets nothing more; a report takes
   nothing; a save takes what was due under the old events and then nothing already past; a basis
   change by `PATCH` and by a file edit with a restart each take nothing already past; after a
   restart, the latest missed occurrence acts, an earlier one does not, and none older than 7 days;
   with device control off nothing is set and no row written, `next` is still answered, and nothing
   is taken later.
4. Wanted value and drops: a scheduled value is sent when no rule holds, `reason` `"event"`; a
   holding rule, the fallback and the winner come first, and the scheduled value is sent once they
   stop; a scheduled value the device reports while a rule outranks it is dropped; an occurrence
   ends a hand switch's pause with `ended_pause` true; each drop in Behavior 7 clears it in memory
   and in storage, a failed write is retried at the next tick, and none of them comes back after a
   restart; a save keeping events keeps it; a stored value no drop has ended is wanted after a
   restart; a device stored at the value while offline that returns at the other value is sent the
   value.
5. Tries (#193): a device that keeps reporting another value gets tries 1, 2, 4, 8, 16 and 30
   minutes apart and no sooner, one `automation.set` each; one that sends nothing after a try, while
   not yet stale, gets them on the same back-off; a wanted value going to none and back to the same
   value does not bring a try sooner; a different value, following, the first report after quiet, a
   save and startup each make the next try start at once; a pending command delays a try; nothing is
   tried while the device is quiet, hidden or not connected; a failed publish is a try;
   `trying_since` and `tries` are answered and cleared as Behavior 10 says.
6. Publishing: each change in Behavior 11 publishes one `automation` event, and a basis change
   re-evaluates every output.
7. API: `rules: []` with events is accepted; `offset` and `days` take their defaults; each save
   gives events new ids, answered in position order, `time: null` on sun events, and an event
   read from `GET` saves unchanged; `DELETE` removes the events; `scheduled` and `next` are
   answered.
8. Site location: `GET` and `PATCH /site/settings`, `GET /site/import` and the import's answer carry
   `latitude` and `longitude`, stored under `site.location`, with the stored `site` value unchanged;
   a `PATCH` of them before the switch answers 409; both `null` clears them and removes the row; one
   changed alone is accepted where the other is set; each writes its audit row; `GET /site` answers
   only `has_location`; the file's `site:` sets them; the area's move copies them; a sun event kept
   after the location is cleared has no occurrence and saves.
9. A tick in which one output's evaluation raises still evaluates the others.
10. Every refusal in the threat model, each its own test.
11. `app/tests/test_migrations.py` covers `0021` upgrading and downgrading.
12. Rollback, checked by hand before the merge and recorded in the PR: the image of `main` before
    this change, run against a database migrated to `0021` holding an output with rules and events
    and one with only events, starts, answers `GET` for both, shows both device pages, saves a rule
    change and deletes an output.
13. Web: the Events fieldsets, their labels and legends, and their `PUT` body (`rules` and
    `events`); Add rules opens with no rule and no event, and a Save with neither sends nothing
    and asks for one until a rule or event is added or the form is canceled; Edit rules on an
    event-only output adds no rule; Sunrise and Sunset not offered for a new event without a
    location, with the note tied by `aria-describedby`; the Remove all question;
    each sentence of Behaviors 14 to 16 in 12-hour and 24-hour clocks; the location page showing an
    event-only output with its sentences, without the winner line; the site location fields, the
    renamed group, switch, dialog, save button and both statuses, and their `PATCH`, with the
    existing tests in `web/src/components/SiteSettings.test.ts` moved to the new strings.
14. `tests/e2e/test_e2e.py`: after `test_rename_the_site_in_sensable` (the area is in Sensable
    then), an admin sets made-up coordinates in Site settings, adds a sunset event on the
    simulator's plug through the form, sees its sentence and the Next line, removes it, and clears
    the coordinates; `test_rename_the_site_in_sensable` moves to the renamed strings.
15. Docs: ADR-0034; architecture.md's automations section and a decision row (D25);
    `docs/api/openapi.json` and `config/sensable.schema.json` regenerated;
    `config/sensable.example.yaml` shows the two keys commented out, so a new install has no
    location; CHANGELOG lines under *Unreleased*. In [automations.md](automations.md),
    [site-area.md](site-area.md) and [automations-by-location.md](automations-by-location.md), every
    passage this spec changes points here: the implementation searches each for "has rules", "while
    it has rules", "property with rules", "no rules", "line naming its winner", its rules count, its
    status reasons, its tries, its form, "time of day and schedules", its #193 Deferred item, "name
    and time zone" and "`site` takes no other key", and the PR lists the passages edited.

### Out of scope

* The alert for a device that does not follow:
  [automation-not-followed.md](automation-not-followed.md) (#317).
* Windows that hold an output for a period (decision 1).
* Dates and one-off events ("on 24 December"); events repeat by day of the week only.
* Outputs other than on/off, as in [automations.md](automations.md).
* A location per device or per location for sunrise and sunset: the site has one.
* Checking that the longitude agrees with the time zone.
* Retrying a command sent by hand from the device page; that is command tracking's, which this
  leaves as it is.

### Deferred

None.

## Threat model

What crosses the boundary: an admin's event fields and the site's latitude and longitude, through
`PUT /devices/{id}/automation/{prop}` and `PATCH /site/settings`, and the same location from
`config/sensable.yaml`, which the operator controls. The values reach a loop that computes
occurrences each tick, so a value that makes that loop slow or throw would stop automation;
Behavior 18 contains a failure to its output, and the 7-day look-back bounds the work. Refused,
each with its own test:

1. A viewer or operator `PUT`ting events (403, as rules are today).
2. More than 20 events, no rules and no events, or a `PUT` without `events` (422).
3. A `time` that is not `HH:MM` within 00:00 to 23:59, a `time` on a sun event, a missing `time`
   on a time event, a `set` other than `on` or `off`, an `at` other than `time`, `sunrise` or
   `sunset`, an unknown field (422).
4. An `offset` outside -180 to 180, not an integer, or a boolean; a non-zero `offset` on a time
   event (422).
5. `days` that is not a list, empty, or with an unknown or repeated day (422).
6. A `latitude` outside -90 to 90 or a `longitude` outside -180 to 180, a non-finite one, a string
   or a boolean, or a `PATCH` that would leave one without the other (422 through the API, as
   `_number` in `alert_config.py` refuses; a startup error from the file, as other invalid
   settings are).
7. The site's coordinates to anyone but an admin: `GET /site` answers `has_location` only, and
   `GET /site/settings` stays admin-only. Sunrise and sunset times, which every signed-in user sees
   in `next` and the status, tell roughly where the site is; that is accepted, since those users
   already know the site.

The repository's CI (`.github/local-suite`) already runs dependency scanning (`pip-audit`, `npm
audit`) and secret scanning (gitleaks).

## Assumptions

* The alert ships separately (#317), split at the spec gate to keep this change reviewable; this
  change exposes `trying_since` and `tries` for it.
* Occurrences are taken on the engine's 30 s tick, so an event acts up to 30 s after its time.
* The scheduled value is stored, so a restart does not lose a value no drop (Behavior 7) has ended
  yet; tries and the back-off are not, so they start over at startup.
* Only the latest missed occurrence acts at startup, so a restart after 11:00 pm turns a light
  off even if its 7:00 pm "on" was missed too. An occurrence while device control is off does not
  act later.
* The scheduled value has no age limit: it is the schedule's state until one of Behavior 7's drops,
  the next occurrence among them, so a plug back after days away is sent it.
* An occurrence ends a pause because a pause exists to protect a hand switch from the rules, and
  the owner wants the next event to override a hand switch. An app command drops the scheduled
  value for the same reason: the person's choice stands until the next event.
* `events_through` is stored when taking moves it past an occurrence, control on or off, on a
  save and on a basis change, not every tick.
* The back-off steps (1, 2, 4, 8, 16, 30 minutes) are chosen here, not settings.
* A device that comes back online but sends no report stays quiet and is not tried until it
  reports, as for rules today.
* With Zigbee2MQTT's `optimistic` echo, a try ends as applied on the echo, and a later real
  report of the old value is a hand switch, which pauses the output and drops the scheduled
  value, as [automations.md](automations.md) accepts for rules; such a device is not tried again
  until the next occurrence or a rule asks.
* `events` is required on `PUT`, so a page from before this change gets a 422 and reloads, rather
  than saving the output without its events.
* The sun math is written here rather than taken from a package, to add no dependency; NOAA's
  published equations are accurate to about a minute at the latitudes people live at. A longitude
  of the wrong sign gives sunrise and sunset at the wrong times; nothing checks it.
* `next` looks 8 days ahead, enough for any weekly event; a sun event at a place with no sunrise
  for 8 days has none.
* A cutover back to a color without this change (ADR-0032) runs against the new table, columns and
  settings rows, which it does not read (`load_site_settings` reads only `SITE_SETTINGS_KEYS`). An
  output with only events has no rules there and is idle. That color neither drops `scheduled`
  nor moves `events_through`, so a cutover forward again sends a stored scheduled value that may
  be stale until the next occurrence replaces it. A `config/sensable.yaml` that sets
  `site.latitude` or `site.longitude` fails that color's start, since its file schema forbids
  unknown keys; the operator removes them first.
* Setting the location through the UI needs the site area moved into Sensable, which is one-way,
  as for the name and time zone.
