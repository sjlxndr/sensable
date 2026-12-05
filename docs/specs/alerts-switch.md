# Spec: alert settings and rules managed in zbui

Status: draft.

**Audience:** whoever implements or reviews the first part of step 3 of
[the configurability plan](../plans/configurability.md) (items S5, N2 and N3, the built-in
alerts' switches of D8, and the levels of D9; ADR-0018 phase 2), and later whoever adds
acknowledging (D10) and per-device alert control (N9 to N12) on top of it. It says what moves
from `config/zbui.yaml` into zbui's database, how alerts behave with levels, what the API
refuses, and what an admin sees.

## Problem

Everything about alerts is set in the `alerts` section of `config/zbui.yaml` (`Alerts` and
`AlertDefaults` in `app/src/zbui/config.py`) and read once at start:

1. **Rules.** `alerts.rules` (`ThresholdRule`): a name, a match on a device, a location or
   both, a property, `above` or `below`, `hysteresis`, `for`, `repeat` and one `severity`.
   `AlertEngine.__init__` in `app/src/zbui/alerts.py` builds `self.rules` from them, and
   `rules_for` matches them on every reading.
2. **Built-in alerts.** `AlertEngine.builtin` hardcodes `offline` and `stale` at warning and
   `battery-low` at info, with hysteresis 5 and a repeat of one day (N2, N3).
   `alerts.defaults` turns `offline` on or off, sets the default `stale_after` (null: only
   devices with their own) and `battery_low` (null: off), and the default `repeat`.
3. **The cap.** `alerts.max_notifications_per_hour`, read by `Notifier._allowed` in
   `app/src/zbui/push.py`.

Changing any of them takes a file edit and `./zbui up`. A rule has one severity, so warning at
30 °C and critical at 35 °C take two rules, which fire two alerts about one reading (N13).

## Behavior

### The area and the switch

1. **The `alerts` area.** Rules, the built-in alerts' settings, the default repeat and the cap
   are one area with one one-way switch, as ADR-0018 decided. Until the switch, the file sets
   them as today. After it, zbui's database does. The file's `alerts` section is still
   validated at start and by `./zbui check`, as every switched area's is, so an invalid
   section still stops the app; a valid change to it changes nothing.
2. **The switch.** `GET /api/v1/alerts/import` (admin) answers what the switch would copy: the
   built-in settings, the default repeat, the cap, and each rule as it will be stored. It also
   lists `unresolved` (rules whose `match.device` names no known device) and `adjusted` (each
   value outside the limits of Behavior 9, with the value it will be stored as).
   * A file rule becomes a rule with the one level its `severity` names, on, at its `above` or
     `below` value, and the other two levels off, with the same id.
   * A `match.device` naming a known device by friendly name or IEEE address is stored as the
     device's id. One naming no known device is stored as written and matches a device whose
     id or friendly name equals it, as today.
   * A value outside the limits is clamped to the nearest one; a name over 60 characters is
     cut to 60. A null `battery_low` becomes battery-low off at 20 percent.
   * `POST /api/v1/alerts/import` stores all of it and marks the area switched in one
     transaction, with one audit row (`alerts.import`), sends the `site` event so open pages
     reload, and re-evaluates which alerts apply (Behavior 6). Both import routes answer 409
     once switched. Alert states keep their keys (`<rule id>|<device id>`), so firing alerts
     stay firing across the switch.
3. **After the switch.** At start the app logs a warning while `config/zbui.yaml` still holds
   an `alerts` section, and `Locations.start` in `app/src/zbui/layout.py` no longer checks the
   file's rules' locations. Every reader of the alert settings reads the database's:
   * the engine (`AlertEngine`);
   * the cap (`Notifier._allowed`);
   * the default stale-after: `_stale_after` in `alerts.py`, `stale_after_default` in
     `GET /site` (`get_site` in `app/src/zbui/api/routes.py`), and the panel staleness window
     (`PanelContext` in `app/src/zbui/panels/kind.py`);
   * the location-delete check (`Locations.delete` in `app/src/zbui/layout.py`, Behavior 8);
   * the rename warning (`name_refs` in `app/src/zbui/naming.py`): a rule whose device is
     stored by friendly name is listed as `alert rule <name>`; a rule stored by device id needs
     no warning;
   * the mute list (`GET /alert-rules`, Behavior 11).

### Levels (D9)

4. **A rule's levels.** A rule has a direction, `above` or `below`, and three levels, `info`,
   `warning` and `critical`, each on or off with its own value. The values of the levels that
   are on are strictly ordered: for `above`, info < warning < critical; for `below`,
   info > warning > critical. A rule with no level on raises nothing.
   * A level is **breached** by a value above it (`above`) or below it (`below`).
   * A value is **back past** a level once it is at or below the level's value minus the rule's
     `hysteresis` (`above`), or at or above the value plus `hysteresis` (`below`).
5. **One alert per device and rule.** Each reading is evaluated against the rule's levels that
   are on:
   * **ok:** if a level is breached, the alert fires at the highest breached level, or, when
     the rule has a `for`, becomes pending at that level.
   * **pending:** if no level is breached, it returns to ok with no event (pending never
     notified). Otherwise its level becomes the highest breached level, and once the breach has
     held for `for` since it became pending, it fires at that level. Escalating while pending
     does not restart `for`.
   * **firing:** if a level above the alert's is breached, it escalates at once to the highest
     breached level. Otherwise it stays at the highest level that is on, no higher than its
     own, that the value is not back past; if that is lower than its own, it eases to it, as
     one event however many levels it passed; if there is none, it resolves (no `eased`
     first).
   * A pending alert's level is shown with `state: pending` wherever pending alerts are shown.
6. **Events and notifications.**
   * Each change is an alert event, with the alert's level as its severity: `fired`,
     `escalated`, `eased`, `resolved` or `reminder`. `alert_events.kind` holds the new kinds,
     and every reader of the kind accepts them: `AlertEvent.kind` in `alerts.py`,
     `AlertEventOut.kind` in `app/src/zbui/api/schemas.py`, `AlertEvent` in
     `web/src/lib/types.ts`, and `docs/api/openapi.json`.
   * `fired`, `escalated` and `reminder` notify at the alert's level. `render` in `push.py`
     titles an escalation "Now critical: <name>" (or the level reached), and the body names the
     breached level's value. `eased` is recorded and sent over SSE, and `Notifier` sends no push
     for it, so a notification already shown stays until replaced.
   * `resolved` carries the highest level the alert reached while firing, so a user who was
     notified at that level and has `push.resolved` on hears that it is over.
   * Escalation resets the reminder clock; reminders repeat at the alert's current level, every
     `repeat` (or the default repeat).
   * `GET /alerts`, the event history, push (`min_severity`, urgency, sticky critical) and the
     UI use the alert's level as its severity.
7. **Re-evaluation after a change.** After the switch and after every change (Behaviors 10 to
   12), the engine re-evaluates every active alert against the settings now in force, using
   the alert's last value: a level turned off or moved is handled as in Behavior 5 (easing or
   resolving with the usual events). An alert ends with a `resolved` event, as `rescope` ends
   one today, when its rule is deleted, its device no longer matches, its rule has no level on,
   its rule's property or direction changed, or its built-in alert is turned off. Its
   `alert_state` row is deleted when its rule is deleted. A built-in's new severity applies to
   its active alerts at once, with no event of its own. The firing-alerts gauge counts only
   alerts whose rule still exists.

### Built-in alerts and settings

8. **Built-in alerts (N2, N3, D8).** Each is on or off, with a severity:
   * `offline`: on or off; severity.
   * `stale`: on or off; severity; a default stale-after (blank: only devices with their own
     stale-after raise it). Off means no device raises it.
   * `battery-low`: on or off; severity; the percent; hysteresis; repeat.

   The default repeat applies to `offline`, `stale` and every rule without its own.
9. **Limits** (the API refuses values outside them, Threat model 3): durations from 1 minute to
   365 days, except `for`, which may be 0; hysteresis 0 or more; the cap 1 to 1000 per hour;
   battery percent 1 to 99; a name per `clean_text` in `app/src/zbui/text.py` (1 to 60
   characters, no control characters); a property 1 to 64 characters with no control
   characters; at most 200 rules.
10. **Changing settings.** `GET /api/v1/alerts/settings` (admin) answers the source, the
    built-in settings, the default repeat, the cap and every rule.
    `PATCH /api/v1/alerts/settings` changes any of the built-in settings, the default repeat
    and the cap; a key left out keeps its value.

### Rules

11. **Changing rules.** `POST /api/v1/alert-rules` adds a rule, `PUT /api/v1/alert-rules/{id}`
    replaces one, and `DELETE /api/v1/alert-rules/{id}` removes one, admin only.
    * A new rule's id is a slug of its name, given a numeric suffix when it equals a built-in's
      id, another rule's, or a rule id in the event history, so a deleted rule's history and
      mutes never attach to a new rule. It never changes, so mutes and alert states survive a
      rename.
    * Every change is audited (`alerts.settings`, `alert_rule.add`, `alert_rule.update`,
      `alert_rule.delete`), applies to the next reading and the next tick without a restart,
      re-evaluates as in Behavior 7, and sends the `site` event.
    * One lock serializes the switch and every alert change. A rule write that names a location
      and a location delete take the locations lock first and the alerts lock second, so a rule
      never ends up naming a deleted location.
    * The body is validated before the switch is checked: a malformed body answers 422 before
      and after the switch; a valid one answers 409 before it.
12. **What a rule matches.** A rule matches all devices, the devices in one location (and the
    locations inside it), one device, or one device only while it is in one location, as `Match`
    does today. Deleting a location a rule names is refused (409, naming the rules), as for file
    rules today. A rule whose device is no longer known stays, matches nothing, and is listed
    with "device not found" until edited or deleted.
13. **Reading for everyone.** `GET /api/v1/alert-rules` (viewer, for muting) lists the
    built-ins that are on, `stale` always, then the rules with at least one level on, by name,
    each with its highest level that is on as `severity`. `GET /api/v1/site` answers
    `alerts_source`. The `site` event's causes in the `/events` description include alert
    changes.

### The UI

14. **The Alerts section** on the Admin page, after Features.
    * Before the switch: it says alerts are set in config/zbui.yaml and offers "Manage alerts
      in zbui", which opens a confirmation listing what will be copied, the `unresolved` rules,
      the `adjusted` values, and that the switch is one-way.
    * After it: the built-in alerts, each with an on/off checkbox, a severity select and its
      own fields; the default repeat and the cap; and the rules, each with its name, what it
      matches, its property and its levels, an Edit and a Delete button, and "Add rule".
    * The rule form: name; location (any, or one, from a select); device (any, or one, from a
      select); property (from the numeric properties devices report, with free text allowed);
      direction; each level's checkbox and value; hysteresis; hold ("for"); repeat (blank: the
      default).
    * Delete asks for confirmation. A refused save shows the API's reason next to the form and
      keeps what was typed. Saves show only once the server has confirmed them.
    * Alerts and events show their level. An eased or escalated event reads "Now warning" or
      "Now critical" in the event history.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the new routes.
Whoever holds an admin session controls them. Rule names and properties reach other users'
notifications and pages. `config/zbui.yaml` is the operator's own, not a boundary.

**Refused:**

1. A viewer or operator calling any write route, `GET /alerts/settings` or either import route:
   403, nothing written.
2. A valid write before the switch, and the switch after it: 409, nothing written.
3. A body with an unknown key, a non-boolean where a boolean belongs, a non-finite or
   non-numeric value, levels that are on but not strictly ordered, a value outside the limits
   of Behavior 9, an unknown severity or direction, or a 201st rule: 422, nothing written.
4. A rule naming a location that does not exist: 422.
5. `PUT` or `DELETE` of an unknown rule id, or of a built-in's id: 404.
6. Writes failing the existing CSRF check: 403.

Rule names and properties are rendered as text in the UI and in notifications, never as HTML.
The local suite already runs dependency and secret scanning.

## Acceptance criteria

Criteria 1 to 11 are tests that fail before the change.

1. Before the switch, the engine and the routes behave as today. `GET /alerts/import`
   answers the copy, with a `severity: info` file rule as one info level, an unknown
   `match.device` in `unresolved`, a rule matching a device and a location kept as both, and
   a 0 percent `battery_low` and a 90-character name in `adjusted`.
2. `POST /alerts/import` copies everything in one transaction with one audit row; a firing
   alert stays firing at the level it had; a second switch answers 409; `GET /site` answers
   `alerts_source: database`.
3. After the switch and a restart, a valid change to the file's `alerts` section changes
   nothing, the warning is logged, and every reader in Behavior 3 uses the database's settings.
4. Levels, `above` and `below` each: a value crossing info, then warning, then critical fires
   once and escalates twice, each notifying at its level with its title; a value dropping from
   critical past warning by `hysteresis` in one reading emits one `eased` to info and no push;
   a value dropping straight below every level emits `resolved` alone, at the highest level
   reached; `for` delays only the first firing and is not restarted by an escalation while
   pending; a level that is off is skipped; escalation resets the reminder clock.
5. Built-ins: each one off ends its active alerts with `resolved`; each severity applies at
   once; each battery setting applies; a blank default stale-after leaves only devices with
   their own.
6. Changes apply without a restart: an added rule fires on the next reading; an edited level
   eases or resolves an active alert as Behavior 7 says; a changed property, or no level on,
   resolves it; a deleted rule's alerts resolve and their rows are gone; the gauge drops.
7. Deleting a location a database rule names is refused; a rule whose device is gone is
   listed as such and matches nothing; a rule write and a location delete run concurrently
   leave no rule naming a missing location.
8. `GET /alert-events` returns `escalated` and `eased` events; push uses the alert's level for
   `min_severity`, urgency and sticky critical, sends nothing for `eased`, and applies the cap
   from the settings in force.
9. `GET /alert-rules` lists the built-ins that are on, `stale`, and the rules with a level on,
   each at its highest level; a new rule named like a deleted one gets a new id.
10. Each refusal of the Threat model, with a test that fails when the refusing check is
    removed, and 422-before-409 ordering.
11. The Alerts section: the switch and its confirmation; the built-in controls; adding,
    editing and deleting a rule, with a refused save keeping the form; levels shown on alerts
    and events. Component tests.
12. `docs/api/openapi.json` regenerated; the migration's tests pass on SQLite and TimescaleDB,
    and an `alert_state` row from before the migration reads at its rule's old severity; the
    running app shows a switch, a rule added in the UI firing on a simulated reading and
    escalating, and its deletion.
13. Docs: the `/events` description, `config/zbui.example.yaml`'s comment on `alerts`, the
    README, `docs/architecture.md`, CHANGELOG, and ADR-0018's open question on a rule whose
    device or location is removed (answered by Behavior 12).

## Out of scope

* Acknowledging an alert (D10, N14) and per-device alert control (N9 to N12): the next two
  specs, built on this one.
* Rule order: rules are listed by name.
* Moving `./zbui check`'s checks to the database: setup cannot reach it (ADR-0017).

## Deferred

None yet.

## Assumptions

* Rules have three levels, `info` included, though D9 names warning and critical: the site's
  own "Greenhouse humidity high" rule is `info`, and importing it as warning would start
  notifying users whose minimum severity is warning.
* Rules live in a new `alert_rules` table (migration `0009`); the built-in settings, the
  default repeat and the cap in one `kv` row, `alerts.settings`, with `alerts.source` for the
  switch. `alert_state` gains `severity` (the alert's level) and `peak` (the highest level it
  reached while firing), both nullable; a null reads as the level the rule or built-in had
  before levels existed, and the engine writes both on the alert's next change.
* `hysteresis` is per rule, as in the file, and applies to every level.
* Out-of-limit file values are clamped at import rather than refused, so the switch never sends
  an admin back to the terminal; the confirmation lists every one.
* Ending an alert because its rule changed sends `resolved`, as `rescope` does today, so users
  told it started are told it ended.
* Easing does not notify: the alert is still active, and the next escalation or reminder will.
* The section goes on the Admin page, as Features did, until the Site settings page exists.
