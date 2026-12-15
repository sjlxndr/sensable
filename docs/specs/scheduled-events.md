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
* **Occurrence**: one instant an event happens. For each local calendar date in the site's time
  zone that is one of its days: its time on that date, or that date's sunrise or sunset at the
  site's location plus its offset. The date owns the occurrence even when the offset moves it
  across midnight.
* **Scheduled value**: the output value its latest occurrence asked for, while it is still wanted
  (Behavior 6).
* **Following**: the output's device reports the output's wanted value in a real report, or, while
  the device is not quiet, its stored value already is the wanted value. Quiet is
  [automations.md](automations.md)'s (Terms): removed, offline, stale, or not reported since one
  of those.
* **Try**: one tracked command (`CommandTracker.record`), with the tracker's own resends; a publish
  that fails is a try that ended at once.

## Behavior

### The site's location

1. The site gains `latitude` (-90 to 90) and `longitude` (-180 to 180), both optional, both set
   or neither. They belong to the site area with the name and time zone and move with it
   ([site-area.md](site-area.md)): the file's `site:` sets them until an admin moves the area into
   Sensable, which copies them. Stored, they sit under a settings key of their own,
   `site.location`, not inside the stored `site` value, so a color without this change reads its
   `site` value as before; a database with no `site.location` has no location.
   * `GET /site/settings` and `POST /site/import`'s answer carry them in `site`, `null` when
     unset.
   * `PATCH /site/settings` takes them in `site` once the area is in Sensable (409 before, as for
     the name), as numbers, or both `null` to clear them. Both-or-neither is judged on the values
     the `PATCH` would leave in force, so a body changing one coordinate of a site that has both is
     accepted. Each changed key writes one audit row as the name and time zone do
     (`site_settings.update`, target `site.latitude` or `site.longitude`, detail `{"value":
     ...}`).
   * `GET /site`, which every signed-in user reads, answers only `has_location`, a boolean.
   * A change to the location or to the time zone sets every output's `events_through` to the
     change's time (Behavior 5), so it makes no occurrence act that the new values put in the
     past.
   * The Administration page's Site section shows them in its group, renamed "Name, time zone and
     location", as Latitude and Longitude, with a note that sunrise and sunset events need them.
     Its "Manage name and time zone" switch becomes "Manage name, time zone and location", and its
     confirmation lists the location.
2. Sunrise and sunset are computed for the site's location with the NOAA solar position equations
   (`app/src/sensable/sun.py`, no new dependency), as the instant the sun's center is 0.833°
   below the horizon, for a local calendar date in the site's time zone. A date with no sunrise
   or no sunset at that location, the poles included, has no occurrence of that event; the
   computation never raises for a latitude in range. `PUT` refuses a `sunrise` or `sunset` event
   while the site has no location (422). A site whose location is cleared later keeps such
   events; they have no occurrences, and the device page says so beside each (Behavior 15).

### Events

3. `AutomationIn` gains `events`, required: 0 to 20 events. `rules` may now be empty; an output
   needs at least one rule or one event (422). An event is `{"set", "at", "time", "offset",
   "days"}`: `set` is `on` or `off`; `at` is `time`, `sunrise` or `sunset`; `time` is `HH:MM`
   (00:00 to 23:59), required for `at: time` and refused otherwise; `offset` is an integer from
   -180 to 180, default 0, refused for `at: time` unless 0; `days` is a non-empty list of distinct
   `mon` to `sun`, default all seven; an unknown field is refused (422), as for rules.
   `AutomationOut` gains `events`, each with its `id`, in position order, and `next`: the output's
   next occurrence after now, `{"at", "value", "event"}`, or `null` when it has none within 8
   days.
4. Times are in the site's time zone (`site.timezone`). A local time that does not exist on a date
   (skipped when clocks go forward) occurs later by the length of the shift, Python's `zoneinfo`
   reading with `fold=0`: 02:30 in America/Chicago on 2026-03-08 occurs at 03:30 CDT. One that
   occurs twice (repeated when clocks go back) occurs at the first.
5. Each output stores `events_through`, the instant up to which its occurrences have been taken. A
   save and a change to the site's location or time zone set it to that time, so an event added
   for a time already past today first occurs tomorrow. Taking runs inside the output's
   evaluation, under its lock, at each tick and at startup: of the occurrences in
   (`events_through`, now], looking back no more than 7 days, the latest (by instant, then by
   event position) becomes the output's scheduled value. `events_through` becomes now, and both
   are stored with an `automation.event` audit row (actor `sensable`, detail `{"property",
   "value", "event", "at", "ended_pause"}`) in one transaction. Occurrences missed while Sensable
   was down are taken this way at startup: only the latest acts. While device control is off,
   occurrences are taken and stored but set nothing. A save waits for a taking under way, and the
   taking after it reads the saved events.
6. An occurrence that sets a scheduled value also ends the output's pause, if it has one, as an
   app command does (`ended_pause` true). The scheduled value stays wanted until:
   * the device follows it;
   * a hand switch, which also starts the pause, as before;
   * an app command for the property through the command route, which also ends any pause, as
     before;
   * the next occurrence, which replaces it;
   * a save that leaves the output no events, or a delete;
   * device control turning off.

   It is stored with the output (`scheduled`). An occurrence writes it with `events_through`; a
   drop decided in memory (a hand switch, while the report is handled) is written as a hand
   switch's pause is, last in the report's handling and again at the next tick if that failed,
   in the same transaction as the pause. After a restart it is still wanted, and a latest missed
   occurrence (Behavior 5) replaces it.
7. The output's **wanted** value ([automations.md](automations.md), Behavior 2) gains one step,
   after the winner and before "none":
   1. none while device control is off, or while the output is paused;
   2. the fallback while any rule reads a quiet sensor;
   3. the value its holding rules ask for, when they agree;
   4. the winner, when they disagree;
   5. the scheduled value, when there is one;
   6. none.

   The status gains reason `event`, with `event` the id of the occurrence's event. The scheduled
   value is the schedule's state: after an "on at 7:00 pm" with no "off" event it is on until the
   device follows, so a rule that held all night and stops at 6:00 am lets it be sent then.

### Sending

8. Evaluation sends as [automations.md](automations.md) Behavior 3 says, with `reason`
   `"event:<id>"` for an `event` status, except when it tries again, which the next behavior
   replaces. `out.tried`, cleared by every real report, goes.
9. **Tries** for one wanted value. A try starts when the output wants a value its device does not
   follow, the device is neither quiet nor hidden, its transport is connected, and no tracked
   command for the property is pending; the pending command always wins. The first try starts at
   once; each next one only once the last has ended (applied, not confirmed or replaced) without
   the device following, and no sooner than 1, 2, 4, 8, 16 and then 30 minutes after the last one
   started, the 30 repeating. A report from the device does not bring a try sooner. The count
   **starts over**, the next try at once, when the wanted value changes or becomes none, when the
   device follows, when the device's first report after being quiet arrives, when the output is
   paused or saved, and at startup. Each try writes one `automation.set` row, so a device that
   never follows adds about 50 a day.
10. The output keeps, in memory, `trying_since`: when the first try for the current wanted value
    began. It is cleared when the device follows, the wanted value changes or becomes none, or the
    output is saved or deleted, and not by the count's other start overs. `AutomationStatusOut`
    gains `trying_since` and `tries` (the count of tries since `trying_since`).

### The alert

11. A built-in alert, ID `automation-not-followed`, kind `automation`, title "Automation not
    followed", after `firmware-update` wherever the built-ins are listed in order. It has settings
    `automation_not_followed`: `on` (default true), `severity` (default `warning`) and `after`
    (default 10 minutes, 1 minute to 24 hours). `GET` and `PATCH /alerts/settings` carry them as
    they carry `firmware_update`, and the file's `alerts.defaults` gains
    `automation_not_followed: true`, which sets `on`. Stored, they sit under a settings key of
    their own, `alerts.automation_not_followed`, not inside the stored alert settings, so a color
    without this change validates its stored settings as before; with no stored key they are the
    defaults. They are named in every place [firmware-updates.md](firmware-updates.md) Behavior 15
    lists, beside `FIRMWARE_DEFAULT` in `alert_config.py` (a default of its own), in the import
    preview in `AlertsAdmin.svelte`, and in each place that tests the kind `"firmware"` (`Kind` in
    `alerts.py`, `rescope`'s built-in branch, `_site_on`, `DeviceAlertRuleOut.kind`, the web's
    `DeviceAlertRule.kind`), except that it reminds where `firmware` does not. The Administration
    page's alert settings gain an "Automation not followed" group with On, Severity and "After
    (minutes)".
12. It fires for a device when any of the device's outputs has had `trying_since` set for more than
    `after` and that output's latest try has ended without the device following, checked on each
    automation tick and after each try, while the device is not quiet. A device back from quiet so
    gets a fresh try before it can fire. One alert per device, whatever number of its outputs are
    not following. It resolves when none of the device's outputs has `trying_since` set and the
    device is not quiet: following, the wanted value going, a save or a delete. While the device is
    quiet it neither fires nor resolves; the `offline` and `stale` alerts speak for it then. It has
    the same per-device override of `on` and `severity`, for any device, and the same gates as
    `offline` (a hidden or unplaced device, a device with its alerts off, a removed device raise
    nothing). It reminds at the site's `repeat`, as `offline` does. A restart leaves a firing alert
    firing, its acknowledgement included; it resolves when the device follows, or `after` past
    startup if no output of the device is trying then, so a restart sends no `resolved` and no new
    `fired` for a device still not following.
13. The push reads "<device>: did not turn <on/off> for <property label>" while firing and
    "<device>: now following its automation" when resolved (`render` in `push.py`), titled as other
    alerts are. The Alerts page lists it with the device's name, and `GET /alert-rules` and a
    device's alert settings list it for every device.

### Device page

14. The Automation rules form gains an **Events** list after the rules, with Add an event and
    Remove event, each event a fieldset: Turn (On, Off), At (A time, Sunrise, Sunset), a time
    field for A time, "Offset (minutes, before is negative)" for Sunrise and Sunset, and seven day
    checkboxes, all checked for a new event. Sunrise and Sunset are disabled, with a note naming
    the Site settings, while the site has no location (`has_location`). Add rules opens the form
    with one rule, as before; Edit rules on an output with events and no rules opens it with none.
    Save sends `rules` and `events`.
15. Events read as sentences after the rules: "On at 7:00 PM", "Off at sunset", "On 30 min before
    sunrise", "Off 15 min after sunset, weekdays" (Monday to Friday), "On at 6:30 AM, Sat and Sun"
    (any other set of days, by short name in week order); a sunrise or sunset event while the site
    has no location adds "(needs the site's location)". The status sentence for `event` is "On:
    the 7:00 PM event since 7:05 PM", or "On: the sunset event since 4:52 PM", with `since` the
    status's start; while `trying_since` is set it adds ", not followed since 7:02 PM". An idle
    output with events and no rules reads "Waiting for the next event" rather than "No rule
    holds". A line under the status reads "Next: off at 11:00 PM" from `next`, with the day when it
    is not today ("Next: on Tue at 7:00 PM").
16. A location's page lists events with the rules, as it lists rules today
    ([automations-by-location.md](automations-by-location.md)). An output there is a property with
    rules or events, so a device with only events shows the section.
17. Each output's evaluation in a tick is its own: an exception in one is logged and the tick goes
    on to the next output.

## Storage

Migration `0021_automation_events`, which only adds (expand-contract, ADR-0032):

* `automation_events`: `id` (never reused), `device_id` and `property` of the output (foreign
  key, cascade), `position`, `at`, `time` (nullable), `offset`, `days` (comma-separated), `set`.
* `automation_outputs.events_through` and `automation_outputs.scheduled` (`on` or `off`), both
  nullable.

The site's location and the alert's settings sit under settings keys of their own (Behaviors 1
and 11). Tries and `trying_since` live in memory.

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
   in America/Chicago occurs at 03:30 CDT and the repeated hour at the first; `next` gives the
   next one, and `null` for a sun event while the site has no location.
3. Taking occurrences: a tick at or after an occurrence sets the scheduled value once and stores
   `events_through` and `scheduled` with an `automation.event` row; a later tick sets nothing more;
   a save, a location change and a time zone change each take no occurrence already past; after a
   restart, the latest missed occurrence acts and an earlier one does not, and none older than 7
   days; with device control off an occurrence sets nothing and is not taken again once control
   is on; a scheduled value not yet followed is still wanted after a restart.
4. Wanted value: a scheduled value is sent when no rule holds, with `reason` `"event:<id>"`; a
   holding rule, the fallback and the winner come first, and the scheduled value is sent once they
   stop; following, a hand switch (stored, also across a restart), an app command, the next
   occurrence, a save leaving no events, a delete and control off each drop it, and a save keeping
   events does not; an occurrence ends a hand switch's pause with `ended_pause` true; a device
   stored at the value while offline that returns at the other value is sent the value.
5. Tries (#193): a device that keeps reporting another value gets its tries 1, 2, 4, 8, 16 and 30
   minutes apart and no sooner, one `automation.set` each; a device that does not report gets them
   on the same back-off; a pending command delays a try; each start over in Behavior 9 sends the
   next try at once; nothing is tried while the device is quiet, hidden or not connected; a failed
   publish is a try; `tries` and `trying_since` are answered.
6. The alert: fires once `trying_since` is `after` old and the device not quiet, with its
   severity; resolves when the device follows, the wanted value goes, or the output is saved or
   deleted; neither fires nor resolves while the device is quiet; one per device across outputs;
   off for the site or the device raises nothing; reminds at the site's `repeat`; a restart sends
   neither `resolved` nor `fired` for a device still not following, and resolves it `after` past
   startup when nothing is trying; the push text of Behavior 13; `GET` and `PATCH
   /alerts/settings` carry `automation_not_followed`, stored under its own key; a database and a
   file without it read the defaults.
7. Site location: `GET` and `PATCH /site/settings` and the import's answer carry `latitude` and
   `longitude`, stored under `site.location`; both `null` clears them; one changed alone is
   accepted where the other is set; each writes its audit row; `GET /site` answers only
   `has_location`; the file's `site:` sets them; the area's move copies them; a sunrise or sunset
   event kept after the location is cleared has no occurrence. A location page lists an output
   with only events.
8. A tick in which one output's evaluation raises still evaluates the others.
9. Every refusal in the threat model, each its own test.
10. `app/tests/test_migrations.py` covers `0021` upgrading and downgrading.
11. Web: the Events fieldsets and their `PUT` body (`rules` and `events`); Edit rules on an
    event-only output adds no rule; Sunrise and Sunset disabled without a location; each event
    sentence of Behavior 15; the `event` status sentence, its "not followed since", "Waiting for the
    next event" and the Next line; the site location fields, the renamed group and switch, and
    their `PATCH`; the alert settings group and its `PATCH`; the location page listing an
    event-only output.
12. `tests/e2e/test_e2e.py`: an admin sets the site's location in Site settings, adds a sunset
    event on the simulator's plug through the form, sees its sentence and the Next line, and
    removes it.
13. Docs: ADR-0034; architecture.md's automations section and a decision row (D25);
    `docs/api/openapi.json` and `config/sensable.schema.json` regenerated; CHANGELOG lines under
    *Unreleased*; and the amended passages point here:
    * [automations.md](automations.md): the Terms (an output has rules or events), Decision 4 and
      Behaviors 8 and 10 (an occurrence also ends a pause), Behavior 2 (the wanted value), Behavior
      3 (tries), Behavior 11 (status reasons), Behavior 12 (rules may be empty beside events),
      Behaviors 16 and 18 (sentences and the form), the Threat model's "No rules" refusal, Storage's
      "tried values", Out of scope, and the #193 Deferred item;
    * [site-area.md](site-area.md): Behavior 2 (the import's answer), Behavior 4 (the file's
      `site:`), Behavior 5 ("takes no other key", "Neither may be null") and Behavior 8 (the group,
      the switch and its confirmation);
    * [automations-by-location.md](automations-by-location.md): Behaviors 1 and 2.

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
occurrences each tick, so a value that makes that loop slow or throw would stop automation;
Behavior 17 contains a failure to its output, and the 7-day look-back bounds the work. Refused,
each with its own test:

1. A viewer or operator `PUT`ting events (403, as rules are today).
2. More than 20 events, or no rules and no events (422), and a `PUT` without `events` (422).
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
   `GET /site/settings` stays admin-only. Sunrise and sunset times, which every signed-in user sees
   in `next` and the status, tell roughly where the site is; that is accepted, since those users
   already know the site.

The repository's CI (`.github/local-suite`) already runs dependency scanning (`pip-audit`, `npm
audit`) and secret scanning (gitleaks).

## Assumptions

* Occurrences are taken on the engine's 30 s tick, so an event acts up to 30 s after its time.
* The scheduled value is stored, so a restart does not drop a value the device has not followed
  yet; tries and `trying_since` are not, so the back-off starts over at startup.
* Only the latest missed occurrence acts at startup, so a restart after 11:00 pm turns a light
  off even if its 7:00 pm "on" was missed too. An occurrence missed while device control was off
  does not act later.
* The scheduled value has no age limit: it is the schedule's state until the device follows or
  the next occurrence, so a plug back after days away is sent it.
* An occurrence ends a pause because a pause exists to protect a hand switch from the rules, and
  the owner wants the next event to override a hand switch. An app command drops the scheduled
  value for the same reason: the person's choice stands until the next event.
* `events_through` is stored only when an occurrence is taken, on a save and on a location or time
  zone change, not every tick.
* The back-off steps (1, 2, 4, 8, 16, 30 minutes) and the alert's 10 minutes are defaults chosen
  here; only `after` is a setting.
* The alert is on by default, unlike `firmware-update`, since a device not following an
  automation is a fault.
* The sun math is written here rather than taken from a package, to add no dependency; NOAA's
  published equations are accurate to about a minute at the latitudes people live at.
* `next` looks 8 days ahead, enough for any weekly event; a sun event at a place with no sunrise
  for 8 days has none.
* A cutover back to a color without this change (ADR-0032) runs against the new tables, columns
  and settings keys, which it does not read; it looks alert states and per-device overrides up by
  rule id, so those for `automation-not-followed` are ignored. An output with only events has no
  rules there and is idle. A `config/sensable.yaml` that sets `site.latitude`, `site.longitude` or
  `alerts.defaults.automation_not_followed` fails that color's start, since its file schema forbids
  unknown keys; the operator removes them first.
* Setting the location through the UI needs the site area moved into Sensable, which is one-way,
  as for the name and time zone.
