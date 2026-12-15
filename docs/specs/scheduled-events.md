# Spec: scheduled events, and automation sends that keep trying

Status: draft (issue #315; fixes #193).

Builds on [automations.md](automations.md). Amends it (an output takes events beside its rules,
and Behavior 3's one try per report becomes the back-off below),
[automations-by-location.md](automations-by-location.md) (an output with only events is listed),
[site-area.md](site-area.md) (the site gains an optional location),
[alerts-switch.md](alerts-switch.md), [alerts-per-device.md](alerts-per-device.md),
[user-prefs.md](user-prefs.md) and [alerts-unplaced-devices.md](alerts-unplaced-devices.md) (a
fifth built-in alert, `automation-not-followed`). Implements
[ADR-0034](../adr/0034-scheduled-events-and-sends-that-keep-trying.md).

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

## Audience

The owner, who schedules lights and reads why a device did not follow; whoever builds it; the
gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* Rules act while their condition holds ([automations.md](automations.md), decision 1); an
  event acts once. An output can have both. A holding rule, a quiet sensor's fallback and the
  winner come first: an event's value is wanted only while none of them asks for anything, and
  stays wanted until it is reached or ends (Behavior 6). A heater with "on below 10 °C" and "off
  at 11:00 pm" stays on while it is cold and goes off once the rule stops holding.
* A hand switch pauses an output's rules ([automations.md](automations.md), decision 2), and the
  owner wants a hand switch to stand until the next event. Both hold: the hand switch pauses the
  rules and drops the event's value; the next event ends the pause, as an app command does
  (decision 4 there).
* "Sent again" against [automations.md](automations.md) Behavior 3, which tries once per wanted
  value until the device reports, and #193, where a device that reports often but ignores `/set`
  gets a new try every 45 s. One policy replaces both: tries on a back-off, whatever the device
  reports (Behavior 9).
* "A certain number of times or for a certain period of time": tries come at back-off intervals
  that depend on the device's reports and availability, so a count means something different on
  each device. The alert counts time (Behavior 11).
* "Optionally specifying location": sunrise and sunset need a latitude and longitude, which the
  site does not have. They are optional site settings; sunrise and sunset events need them
  (Behavior 2).

## Decisions

1. An event sets its output once, at its time, not for a period (owner, 2026-12-14). Rejected: a
   window that holds the output (a hand switch would be undone after the pause, and "off at
   11:00 pm" needs a second window).
2. Every automation send keeps trying on one back-off until the device reports the wanted value
   or the output stops wanting it, and an alert fires when it has not followed for a set time
   (owner, 2026-12-14). Rejected: events only (two retry behaviors in one engine, #193 left
   open); a count of tries (means a different time on each device).

## Terms

* **Event**: one of an output's scheduled actions: a `set` (on or off), an `at` (`time`,
  `sunrise` or `sunset`), a `time` (`HH:MM`, for `time`), an `offset` in minutes (for `sunrise`
  and `sunset`; negative is before) and the `days` of the week it occurs on.
* **Occurrence**: one instant an event happens: on each of its days, at its time in the site's
  time zone, or at that day's sunrise or sunset at the site's location plus its offset.
* **Scheduled value**: the output value its latest occurrence asked for, while it is still
  wanted (Behavior 6).
* **Try**: one tracked command (`CommandTracker.record`), with the tracker's own resends.
* **Following**: an output's device reports the output's wanted value.

## Behavior

### The site's location

1. The site gains `latitude` (-90 to 90) and `longitude` (-180 to 180), both optional, both set
   or neither. They sit in the site area with the name and time zone, and move with it: the file's
   `site:` sets them until an admin moves the area into Sensable, which copies them
   ([site-area.md](site-area.md)). `GET /site/settings` answers them in `site`, as `null` when
   unset; `PATCH /site/settings` takes them in `site` once the area is in Sensable, as numbers or
   both `null` to clear them. Both-or-neither is judged on the values the `PATCH` would leave in
   force, so a body changing one coordinate of a site that has both is accepted. Each changed key
   writes one audit row as the name and time zone do (`site_settings.update`, target
   `site.latitude` or `site.longitude`, detail `{"value": ...}`). `GET /site`, which every
   signed-in user reads, answers only `has_location`, a boolean, so the site's coordinates reach
   admins alone. The Administration page's Site section shows them in its
   "Name and time zone" group, renamed "Name, time zone and location", as Latitude and Longitude
   with a note that sunrise and sunset events need them.
2. Sunrise and sunset are computed for the site's location with the NOAA solar position equations
   (`app/src/sensable/sun.py`, no new dependency), as the instant the sun's center is 0.833°
   below the horizon. A day with no sunrise or no sunset at that location has no occurrence of
   that event. `PUT` refuses a `sunrise` or `sunset` event while the site has no location (422).
   A site whose location is cleared later keeps such events; they have no occurrences, and the
   device page says so beside each (Behavior 15).

### Events

3. `AutomationIn` gains `events`: 0 to 20 events. `rules` may now be empty; an output needs at
   least one rule or one event (422). An event is `{"set", "at", "time", "offset", "days"}`:
   `time` is `HH:MM` (00:00 to 23:59), required for `at: time` and refused otherwise; `offset` is
   an integer from -180 to 180, default 0, refused for `at: time` unless 0; `days` is a non-empty
   list of distinct `mon` to `sun`, default all seven; `set` is `on` or `off` and `at` one of
   `time`, `sunrise` and `sunset`; an unknown field is refused (422), as for rules.
   `AutomationOut` gains `events`, each with its `id`, in position order, and `next`: the output's
   next occurrence after now, `{"at", "value", "event"}`, or `null` when it has none within 8
   days.
4. Times are in the site's time zone (`site.timezone`). A local time that does not exist on a day
   (the hour skipped when clocks go forward) occurs an hour later by the clock: 02:30 in
   America/Chicago on 2026-03-08 occurs at 03:30 CDT, Python's `zoneinfo` reading with `fold=0`.
   One that occurs twice (the hour repeated when clocks go back) occurs at the first.
5. Each output stores `events_through`, the instant up to which its occurrences have been taken.
   A save sets it to the save's time, so an event added for a time already past today first occurs
   tomorrow. Each tick, and at startup, the occurrences in (`events_through`, now] are taken: when
   there is any, the latest one (by instant, then by event position) becomes the output's scheduled
   value, `events_through` becomes now and is stored, and an `automation.event` audit row, actor
   `sensable`, detail `{"property", "value", "event", "at"}`, is written with it in one
   transaction. Occurrences missed while Sensable was down are taken this way at startup: only the
   latest acts. While device control is off, occurrences are taken and stored but set nothing.
6. An occurrence that sets a scheduled value also ends the output's pause, if it has one, as an
   app command does. The scheduled value stays wanted until the output's device reports it, a hand
   switch (which also starts the pause, as before), the next occurrence (which replaces it), a save
   or delete of the output, or device control turning off. It is stored with the output
   (`scheduled`), written when an occurrence sets it and when it is dropped, so after a restart it
   is still wanted, and a latest missed occurrence (Behavior 5) replaces it.
7. The output's **wanted** value ([automations.md](automations.md), Behavior 2) gains one step,
   after the winner and before "none":
   1. none while device control is off, or while the output is paused;
   2. the fallback while any rule reads a quiet sensor;
   3. the value its holding rules ask for, when they agree;
   4. the winner, when they disagree;
   5. the scheduled value, when there is one;
   6. none.

   The status gains reason `event`, with `event` the id of the occurrence's event.

### Sending

8. Evaluation sends as [automations.md](automations.md) Behavior 3 says, with `reason` the
   event's id as `"event:<id>"` for an `event` status, except when it tries again, which the next
   behavior replaces. `out.tried`, cleared by every real report, goes.
9. **Tries** for one wanted value: the first at once; each next one only once the last has ended
   (applied, not confirmed or replaced) without the device following, and no sooner than 1, 2, 4,
   8, 16 and then 30 minutes after the last one started, the 30 repeating. A report from the device
   does not bring a try sooner. The count starts over, with a try at once, when the wanted value
   changes, when the device follows, and when the device's first report after being quiet arrives.
   Nothing is tried while the device is quiet or hidden, as before. Each try writes one
   `automation.set` row, so a device that never follows adds about 50 a day.
10. The output keeps, in memory, `trying_since`: when the first try since the count last started
    over (Behavior 9) started. Each start over clears it and the try that follows sets it; it is
    also cleared when the device follows, the wanted value becomes none, or the output is saved or
    deleted. `AutomationStatusOut` gains `trying_since` and `tries` (the count of tries since then).

### The alert

11. A built-in alert, ID `automation-not-followed`, kind `automation`, title "Automation not
    followed", after `firmware-update` wherever the built-ins are listed in order. `AlertSettings`
    gains `automation_not_followed` with `on` (default true), `severity` (default `warning`) and
    `after` (default 10 minutes, 1 minute to 24 hours), as a field with that default, so stored
    settings without it read the defaults. It is carried and named everywhere `firmware_update` is
    ([firmware-updates.md](firmware-updates.md), Behavior 15, which lists the places), and the
    file's `alerts.defaults` gains `automation_not_followed: true`. That list is not every place:
    `FIRMWARE_DEFAULT` in `config.py` and the import preview in `AlertsAdmin.svelte` name it too,
    so the places are every hit of `grep -rn 'firmware_update\|firmware-update'` in `app/src`,
    `web/src` and `config/`. The Administration page's alert settings gain an "Automation not
    followed" group with On, Severity and "After (minutes)".
12. It fires for the output's device when one of its outputs' `trying_since` is more than
    `after` ago and the device is not quiet, checked on each automation tick and after each try.
    One alert per device, whatever number of its outputs are not following; it resolves when none
    is. It has the same per-device override of `on` and `severity` and the same gates as `offline`
    (a hidden or unplaced device, a device with its alerts off, a removed device raise nothing).
    An override is allowed for any device. It reminds at the site's `repeat`, as `offline` does.
    Its state is stored as other alerts' are, but `trying_since` is not, so an alert firing at
    startup resolves at the first tick and fires again if the output still does not follow for
    `after`.
13. The push and the Alerts page show it as "Automation not followed" with the device's name;
    the device page's status sentence says why (Behavior 15).

### Device page

14. The Automation rules form gains an **Events** list after the rules, with Add an event and
    Remove event, each event a fieldset: Turn (On, Off), At (A time, Sunrise, Sunset), a time
    field for A time, "Offset (minutes, before is negative)" for Sunrise and Sunset, and seven day
    checkboxes, all checked for a new event. Sunrise and Sunset are disabled, with a note naming
    the Site settings, while the site has no location. Add rules opens the form with one rule, as
    before, and the rule can be removed to leave only events.
15. Events read as sentences after the rules: "On at 7:00 PM", "Off at sunset", "On 30 min before
    sunrise", "Off 15 min after sunset, weekdays" (Monday to Friday), "On at 6:30 AM, Sat and Sun"
    (any other set of days, by short name in week order); a sunrise or sunset event while the site
    has no location adds "(needs the site's location)". The status sentence for `event` is "On:
    the 7:00 PM event since 7:00 PM"; while `trying_since` is set it adds ", not followed since
    7:02 PM"; and a line under the status reads "Next: off at 11:00 PM" from `next`, with the day
    when it is not today ("Next: on Tue at 7:00 PM").
16. A location's page lists events with the rules, as it lists rules today
    ([automations-by-location.md](automations-by-location.md)). An output there is a property with
    rules or events, so a device with only events shows the section.

## Storage

Migration `0021_automation_events`, which only adds (expand-contract, ADR-0032):

* `automation_events`: `id` (never reused), `device_id` and `property` of the output (foreign
  key, cascade), `position`, `at`, `time` (nullable), `offset`, `days` (comma-separated), `set`.
* `automation_outputs.events_through` and `automation_outputs.scheduled` (`on` or `off`), both
  nullable.

The site's location lives in the stored site area; the alert settings in the stored alert
settings. Tries and `trying_since` live in memory.

## Scope

### In scope

Acceptance criteria. Backend tests extend `app/tests/test_automations.py` (already on the
TimescaleDB list) with the same drivers; the sun math has `app/tests/test_sun.py`. Web tests sit
beside their component.

1. Sun: sunrise and sunset for known places and dates within 2 minutes of published NOAA values
   (for example Chicago on 2026-06-21 and 2026-12-21, Sydney on 2026-06-21); a polar day and a
   polar night have none.
2. Occurrences: a time event occurs at its time on its days only; a sun event at sunrise or sunset
   plus its offset; the skipped and repeated local hours as Behavior 4 says; `next` gives the next
   one, and `null` for a sun event while the site has no location; 02:30 on 2026-03-08 in
   America/Chicago occurs at 03:30 CDT.
3. Taking occurrences: a tick at or after an occurrence sets the scheduled value once and stores
   `events_through` with an `automation.event` row; a later tick sets nothing more; a save does not
   take an occurrence already past; after a restart, the latest missed occurrence acts and an
   earlier one does not; with device control off an occurrence sets nothing and is not taken
   again once control is on; a scheduled value not yet followed is still wanted after a
   restart.
4. Wanted value: a scheduled value is sent when no rule holds; a holding rule, the fallback and
   the winner come first, and the scheduled value is sent once they stop; the device reporting
   the value, a hand switch, the next occurrence, a save and control off each drop it; an
   occurrence ends a pause with an output paused by a hand switch.
5. Tries (#193): a device that keeps reporting another value gets its tries 1, 2, 4, 8, 16 and 30
   minutes apart and no sooner, one `automation.set` each; a device that does not report gets them
   on the same back-off; the count starts over on a new wanted value, on following, and on the
   first report after quiet; nothing is tried while quiet or hidden.
6. The alert: fires once `trying_since` is `after` old and the device not quiet, with its
   severity; resolves when the device follows, the wanted value goes, or the output is deleted;
   one per device across outputs; off for the site or the device raises nothing; reminds at the
   site's `repeat`; the settings `PATCH` and `GET` carry `automation_not_followed`; a file without
   the key reads the defaults.
7. Site location: `GET` and `PATCH /site/settings` carry `latitude` and `longitude`, both `null`
   clears them, one changed alone is accepted where the other is set, and each writes its audit
   row; `GET /site` answers only `has_location`; the file's `site:` sets them; the area's move
   copies them. A location page lists an output with only events.
8. Every refusal in the threat model, each its own test.
9. `app/tests/test_migrations.py` covers `0021` upgrading and downgrading.
10. Web: the Events fieldsets and their `PUT` body; Sunrise and Sunset disabled without a
    location; each event sentence of Behavior 15; the `event` status sentence, its "not followed
    since" and the Next line; the site location fields and their `PATCH`; the alert settings group
    and its `PATCH`.
11. `tests/e2e/test_e2e.py`: an admin adds an event on the simulator's plug through the form, sees
    its sentence and the Next line, and removes it; the site's location is set in Site settings.
12. Docs: ADR-0034; architecture.md's automations section and a decision row (D25);
    [automations.md](automations.md)'s Terms (an output has rules or events), Behavior 3, Behavior
    11's status reasons, Behavior 12's count of rules, the Threat model's "No rules" refusal, Out
    of scope and the #193 Deferred item point here; [site-area.md](site-area.md)'s Behavior 5
    ("takes no other key", "Neither may be null") and Behavior 8's group name; and
    [automations-by-location.md](automations-by-location.md)'s Behavior 1 and 2 name events;
    `docs/api/openapi.json` and `config/sensable.schema.json` are regenerated; CHANGELOG has
    lines under *Unreleased*.

### Out of scope

* Windows that hold an output for a period (decision 1).
* Dates and one-off events ("on 24 December"); events repeat by day of the week only.
* Outputs other than on/off, as in [automations.md](automations.md).
* A location per device or per location for sunrise and sunset: the site has one.
* Retrying a command sent by hand from the device page; that is command tracking's, which this
  leaves as it is.

### Deferred

* Sunrise and sunset from the browser's location as a suggestion in Site settings.

## Threat model

What crosses the boundary: an admin's event fields and the site's latitude and longitude, through
`PUT /devices/{id}/automation/{prop}` and `PATCH /site/settings`, and the same location from
`config/sensable.yaml`, which the operator controls. The values reach a loop that computes
occurrences each tick, so a value that makes that loop slow or throw stops every output's
automation. Refused, each with its own test:

1. A viewer or operator `PUT`ting events (403, as rules are today).
2. More than 20 events (422).
3. A `time` that is not `HH:MM` within 00:00 to 23:59, a `time` on a sun event, a missing `time`
   on a time event, a `set` other than `on` or `off`, an `at` other than `time`, `sunrise` or
   `sunset`, an unknown field (422).
4. An `offset` outside -180 to 180, a non-zero `offset` on a time event (422).
5. Empty `days`, an unknown day, a repeated day (422).
6. A `sunrise` or `sunset` event while the site has no location (422).
7. A `latitude` outside -90 to 90 or a `longitude` outside -180 to 180, a non-finite one, or a
   `PATCH` that would leave one without the other (422 through the API; a startup error from the
   file, as other invalid settings are).
8. An `after` outside 1 minute to 24 hours (422).
9. The site's coordinates to anyone but an admin: `GET /site` answers `has_location` only, and
   `GET /site/settings` stays admin-only.

The repository's CI (`.github/local-suite`) already runs dependency scanning (`pip-audit`, `npm
audit`) and secret scanning (gitleaks).

## Assumptions

* Occurrences are taken on the engine's 30 s tick, so an event acts up to 30 s after its time.
* The scheduled value is stored, so a restart does not drop a value the device has not followed
  yet; tries and `trying_since` are not, so the back-off and the alert's clock start over.
* Only the latest missed occurrence acts at startup, so a restart after 11:00 pm turns a light
  off even if its 7:00 pm "on" was missed too.
* An occurrence ends a pause because a pause exists to protect a hand switch from the rules, and
  the owner wants the next event to override a hand switch.
* `events_through` is stored only when an occurrence is taken, not every tick.
* The back-off steps (1, 2, 4, 8, 16, 30 minutes) and the alert's 10 minutes are defaults chosen
  here; only `after` is a setting.
* The alert is on by default, unlike `firmware-update`, since a device not following an
  automation is a fault.
* The sun math is written here rather than taken from a package, to add no dependency; NOAA's
  published equations are accurate to about a minute at the latitudes people live at.
* `next` looks 8 days ahead, enough for any weekly event.
