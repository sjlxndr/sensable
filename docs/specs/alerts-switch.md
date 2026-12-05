# Spec: alert settings and rules managed in zbui

Status: draft.

**Audience:** whoever implements or reviews the first part of step 3 of
[the configurability plan](../plans/configurability.md) (items S5, N2 and N3, the built-in
alerts' switches of D8, and the levels of D9; ADR-0018 phase 2), and later whoever adds
acknowledging (D10) and per-device alert control (N9 to N12) on top of it. It says what moves
from `config/zbui.yaml` into zbui's database, how alerts behave with levels, what the API
refuses, and what an admin sees.

## Problem

Everything about alerts is set in the `alerts` section of `config/zbui.yaml` (`Alerts` in
`app/src/zbui/config.py`) and read once at start:

1. **Rules.** `alerts.rules` (`ThresholdRule`): a name, a match on one device or one location,
   a property, `above` or `below`, `hysteresis`, `for`, `repeat` and one `severity`.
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

1. **The `alerts` area.** Rules, the built-in alerts' settings, the default repeat and the cap
   are one area with one one-way switch, as ADR-0018 decided. Until the switch, the file sets
   them as today. After it, zbui's database does, and the file's `alerts` section is ignored
   except as below.
2. **Levels (D9).** A rule has three levels, `info`, `warning` and `critical`, each on or off
   with its own value, and a direction, `above` or `below`. With direction `above`, a level is
   breached when the value is above the level's value; with `below`, when it is below it.
   * The levels that are on are ordered: for `above`, info < warning < critical; for `below`,
     info > warning > critical. A rule may have no level on; it then raises nothing.
   * A device's alert for a rule is at the highest level whose value is breached. It fires at
     the first level breached once the breach has held for the rule's `for`. It escalates at
     once when a higher level is breached, and drops back to a lower level once the value is
     `hysteresis` back past the higher level's value. It clears once the value is `hysteresis`
     back past the lowest level that is on.
   * Each change is an alert event: `fired`, `escalated`, `eased` (dropped to a lower level),
     `resolved`, or `reminder`. `fired`, `escalated` and `reminder` notify, at the alert's
     level; `eased` and `resolved` are recorded and sent over SSE but do not notify, except
     that `resolved` notifies users whose `push.resolved` is on, as today.
   * The alert's current level is its severity everywhere severity is shown or filtered:
     `GET /alerts`, alert events, push (`min_severity`, urgency, sticky critical) and the UI.
3. **Built-in alerts (N2, N3, D8).** Each is on or off, with a severity:
   * `offline`: on or off; severity.
   * `stale`: on or off; severity; a default stale-after (blank: only devices with their own
     stale-after raise it). Off means no device raises it.
   * `battery-low`: on or off; severity; the percent; hysteresis; repeat.
   The default repeat applies to `offline`, `stale` and every rule without its own.
4. **The switch.** `GET /api/v1/alerts/import` answers what the switch would copy: the
   built-in settings, the default repeat, the cap, and each rule, with `unresolved` listing
   rules whose `match.device` names no known device. A file rule becomes a rule with the one
   level its `severity` names, on, at its `above` or `below` value, and the other two levels
   off. A `match.device` naming a known device by friendly name or IEEE address is stored as
   the device's id; one naming no known device is stored as written and matches a device whose
   id or friendly name equals it, as today. `POST /api/v1/alerts/import` stores all of it and
   marks the area switched in one transaction, with one audit row (`alerts.import`), tells
   open pages to reload (`site`), and re-evaluates which alerts apply (`rescope`). Both answer
   409 once switched. Alert states keep their keys (`<rule id>|<device id>`), so firing alerts
   stay firing across the switch.
5. **After the switch.** At start the app logs a warning while `config/zbui.yaml` still holds an
   `alerts` section. `./zbui check` and setup still validate the file's rules as today. The
   database's rules, not the file's, are what `Locations` checks before deleting a location
   (Behavior 8), what renaming a device warns about (`name_refs` in `app/src/zbui/naming.py`),
   and what users mute (`GET /alert-rules`).
6. **Changing settings.** `GET /api/v1/alerts/settings` (admin) answers the source, the
   built-in settings, the default repeat, the cap and every rule. `PATCH /api/v1/alerts/settings`
   changes any of the built-in settings, the default repeat and the cap; a key left out keeps
   its value.
7. **Changing rules.** `POST /api/v1/alert-rules` adds a rule, `PUT /api/v1/alert-rules/{id}`
   replaces one, and `DELETE /api/v1/alert-rules/{id}` removes one, admin only. A rule's id is
   a slug of its name at creation, made unique, and never changes. Deleting a rule returns its
   alerts to ok without notifying. Every change is audited (`alerts.settings`, `alert_rule.add`,
   `alert_rule.update`, `alert_rule.delete`), applies to the next reading and the next tick
   without a restart, re-evaluates which alerts apply (`rescope`), and sends the `site` event.
   One lock serializes the switch and every change.
8. **What a rule names.** A rule matches all devices, one location (and the locations inside
   it), or one device. Deleting a location a rule names is refused (409, naming the rules), as
   for file rules today. A rule whose device is no longer known stays, matches nothing, and is
   listed with "device not found" until edited or deleted.
9. **Reading for everyone.** `GET /api/v1/alert-rules` (viewer, for muting) lists the built-ins
   that are on, `stale` always, then the rules by name, each with its highest level that is on
   as `severity`. `GET /api/v1/site` answers `alerts_source` and reads `stale_after_default`
   from the settings in force.
10. **The UI.** An Alerts section on the Admin page, after Features.
    * Before the switch: it says alerts are set in config/zbui.yaml and offers "Manage alerts
      in zbui", which opens a confirmation listing what will be copied, the `unresolved` rules,
      and that the switch is one-way.
    * After it: the built-in alerts, each with an on/off checkbox, a severity select and its
      own fields; the default repeat and the cap; and the rules, each with its name, what it
      applies to, its property and its levels, an Edit and a Delete button, and "Add rule".
    * The rule form: name; applies to (all devices, a location, or a device, from selects);
      property (from the numeric properties devices report, with free text allowed); direction;
      each level's checkbox and value; hysteresis; hold ("for"); repeat (blank: the default).
    * Delete asks for confirmation. A refused save shows the API's reason next to the form and
      keeps what was typed. Saves are confirmed by the server before they show.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the new routes.
Whoever holds an admin session controls them. Rule names reach other users' notifications and
pages. `config/zbui.yaml` is the operator's own, not a boundary.

**Refused:**

1. A viewer or operator calling any write route, `GET /alerts/settings` or either import route:
   403, nothing written.
2. Any write before the switch, and the switch after it: 409, nothing written.
3. A body with an unknown key, a non-boolean where a boolean belongs, a non-finite or
   non-numeric value, levels out of order, a negative hysteresis, a duration outside
   1 minute to 365 days (hold may be 0; the cap 1 to 1000; battery percent 1 to 99), an unknown
   severity or direction, or a name that is empty, over 80 characters or holds control
   characters (`clean_text`): 422, nothing written.
4. A rule naming a location that does not exist: 422. A rule whose generated id would equal a
   built-in's (`offline`, `stale`, `battery-low`) gets a suffix, as any other collision does.
5. `PUT` or `DELETE` of an unknown rule id, or of a built-in's id: 404.
6. Writes failing the existing CSRF check: 403.

Rule names are rendered as text in the UI and in notifications, never as HTML. The local suite
already runs dependency and secret scanning.

## Acceptance criteria

Criteria 1 to 10 are tests that fail before the change.

1. Before the switch, the engine and the routes behave as today, and `GET /alerts/import`
   answers the copy, with a `severity: info` file rule as one info level and an unknown
   `match.device` in `unresolved`.
2. `POST /alerts/import` copies everything in one transaction with one audit row; a firing
   alert stays firing; a second switch answers 409.
3. After the switch and a restart, a changed `config/zbui.yaml` `alerts` section changes
   nothing, and the warning is logged.
4. Levels: a value crossing info, then warning, then critical fires once and escalates twice,
   each notifying at its level; easing back past a level by `hysteresis` emits `eased`
   without a notification; clearing the lowest level resolves. `for` delays only the first
   firing. A level turned off is skipped.
5. Built-ins: each switch off stops its alert (and returns firing ones to ok); each severity
   and battery setting applies; a blank default stale-after leaves only devices with their own.
6. Rule changes apply without a restart: an added rule fires on the next reading, an edited
   level changes the next evaluation, a deleted rule's alerts return to ok without notifying.
7. Deleting a location a database rule names is refused; a rule whose device is gone is
   listed as such and matches nothing.
8. Push uses the alert's level for `min_severity`, urgency and sticky critical, and the cap
   from the settings in force.
9. Each refusal of the Threat model, with a test that fails when the refusing check is removed.
10. The Alerts section: the switch and its confirmation; the built-in controls; adding,
    editing and deleting a rule, with a refused save keeping the form. Component tests.
11. `docs/api/openapi.json` regenerated; migration tests for the new columns and table pass on
    SQLite and TimescaleDB; the running app shows a switch, a rule added in the UI firing on a
    simulated reading and escalating, and its deletion.

## Out of scope

* Acknowledging an alert (D10, N14) and per-device alert control (N9 to N12): the next two
  specs, built on this one.
* Rule order: rules are listed by name.
* Moving `./zbui check`'s location checks to the database: setup cannot reach it (ADR-0017).

## Deferred

None yet.

## Assumptions

* Rules have three levels, `info` included, though D9 names warning and critical: the site's
  own "Greenhouse humidity high" rule is `info`, and importing it as warning would start
  notifying users whose minimum severity is warning.
* Rules live in a new `alert_rules` table (migration `0009`); the built-in settings, the default
  repeat and the cap in one `kv` row, `alerts.settings`, with `alerts.source` for the switch.
  `alert_state` gains `severity`, the alert's current level.
* `hysteresis` is per rule, as in the file, and applies to every level.
* A new rule's id is a slug of its name like a file rule's; ids never change, so mutes and alert
  states survive a rename of the rule.
* The section goes on the Admin page, as Features did, until the Site settings page exists.
* De-escalation does not notify: the alert is still active, and the next escalation or
  reminder will.
