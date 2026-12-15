# Spec: alert settings and rules managed in zbui

Status: implemented (PR #159). Cites decisions D9 and D10 of the configurability plan, which
land with PR #158.

Amended by [automation-not-followed.md](automation-not-followed.md): a fifth built-in alert,
`automation-not-followed`, with its settings under a `kv` key of its own, which the switch does
not write.

Amended by [firmware-updates.md](firmware-updates.md): a fourth built-in alert, `firmware-update`,
with its own settings (`firmware_update`) copied by the switch.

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
2. **Built-in alerts.** `AlertEngine.builtin` hardcodes `offline` and `stale` at warning,
   repeating at the default repeat, and `battery-low` at info, with hysteresis 5 and a repeat
   of one day (N2, N3). `alerts.defaults` turns `offline` on or off, sets the default
   `stale_after` (null or 0: only devices with their own) and `battery_low` (null: off), and
   the default `repeat`.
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
   lists `unresolved` (rules whose `match.device` names no known device), `adjusted` (each
   value that will be stored differently, with the value it will be stored as) and `dropped`
   (rules that will not be copied, each with its reason).
   * A file rule becomes a rule with the same id and the one level its `severity` names, on,
     at its `above` or `below` value; the other two levels are off with no value.
   * A `match.device` naming a known device by friendly name or IEEE address is stored as the
     device's id. One naming no known device is stored as written and matches a device whose
     id or friendly name equals it, as today.
   * The built-ins are copied as they behave today: `offline` on or off as the file says, at
     warning; `stale` on, at warning, with the file's default stale-after (blank when null or
     0); `battery-low` on at the file's percent, or off at 20 percent when it is null or 0, at
     info, with hysteresis 5 and a repeat of one day.
   * A zero keeps its meaning: a rule's `repeat` of 0 becomes blank (the default repeat), and
     a default `repeat` of 0 becomes blank (no reminders).
   * Any other value outside the limits of Behavior 9 is clamped to the nearest limit. A name
     has its control characters removed, then is cut to 60 characters, then trimmed as
     `clean_text` trims; a name left empty becomes the rule's id, cut to 60 characters.
   * A rule is dropped when its property breaks the limits, its `above`, `below` or
     `hysteresis` is not finite, its `match.location` names no location in zbui, or its
     unresolved `match.device` is over 64 characters or holds control characters; so is every
     rule after the 200th. A dropped rule's active alerts and mutes go as a deleted rule's do
     (Behavior 7).
   * `POST /api/v1/alerts/import` stores all of it and marks the area switched in one
     transaction, with one audit row (`alerts.import`), sends the `site` event so open pages
     reload, and re-evaluates active alerts (Behavior 7). Both import routes answer 409 once
     switched. Alert states keep their keys (`<rule id>|<device id>`), so firing alerts stay
     firing across the switch, except where Behavior 7 ends them.
3. **After the switch.** At start the app logs a warning while `config/zbui.yaml` still holds
   an `alerts` section, and `Locations.start` in `app/src/zbui/layout.py` no longer checks the
   file's rules' locations. Every reader of the alert settings reads the database's:
   * the engine (`AlertEngine`);
   * the cap (`Notifier._allowed`);
   * the default stale-after: `stale_after` in `alerts.py`, `stale_after_default` in
     `GET /site` (`get_site` in `app/src/zbui/api/routes.py`), and the panel staleness window
     (`PanelContext` in `app/src/zbui/panels/kind.py`);
   * the location-delete check (`Locations.delete` in `app/src/zbui/layout.py`, Behavior 12);
   * the rename warning (`name_refs` in `app/src/zbui/naming.py`): a rule whose device is
     stored by friendly name is listed as `alert rule <name>`; a rule stored by device id needs
     no warning;
   * the mute list (`GET /alert-rules`, Behavior 13).

### Levels (D9)

4. **A rule's levels.** A rule has a direction, `above` or `below`, and three levels, `info`,
   `warning` and `critical`, each on or off with a value. An off level may hold a value or
   none; the values of the levels that are on are strictly ordered: for `above`,
   info < warning < critical; for `below`, info > warning > critical. A rule with no level on
   raises nothing.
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
   * Each change is an alert event: `fired`, `escalated`, `eased`, `resolved` or `reminder`.
     Its severity is the alert's level, except that `resolved` carries the highest level the
     alert reached while firing (its peak), so a user notified at that level who has
     `push.resolved` on hears that it is over.
   * `alert_events.kind` holds the new kinds, and every reader of the kind accepts them:
     `AlertEvent.kind` in `alerts.py`, `AlertEventOut.kind` in `app/src/zbui/api/schemas.py`,
     `AlertEvent` in `web/src/lib/types.ts`, and `docs/api/openapi.json`.
   * One title is used for the stored event (`AlertEngine._emit`) and the push (`render` in
     `push.py`): `<name>` for `fired`, "Still active: `<name>`" for `reminder`, "`<name>`: now
     `<level>`" for `escalated` and `eased`, and "Resolved: `<name>`" for `resolved`. A
     threshold alert's push body names the breached level's value.
   * `fired`, `escalated` and `reminder` notify at the alert's level, and `resolved` notifies as
     above. `Notifier` sends no push for `eased`, so a notification already shown stays until
     the next one for that alert replaces it.
   * Escalation resets the reminder clock; reminders repeat at the alert's current level, every
     `repeat` (or the default repeat; none when that is blank).
   * `GET /alerts`, the event history, push (`min_severity`, urgency, sticky critical) and the
     UI use the alert's level as its severity.
7. **Re-evaluation after a change.** After the switch, after every change (Behaviors 10 and 11),
   and after a location is deleted or moved, the engine re-evaluates every active alert against
   the settings now in force, using the alert's last value: a level turned off or moved is
   handled as in Behavior 5 (easing or resolving with the usual events).
   * An alert ends when its rule is deleted, its device no longer matches, its rule has no level on,
     its rule's property or direction changed, its built-in alert is turned off, or, for `stale`,
     the default stale-after is blanked and its device has none of its own. A firing alert ends with
     a `resolved` event, as `rescope` ends one today; a pending one returns to ok with no event.
     While locations are managed in zbui, an alert also ends, with no event, when a device
     Zigbee2MQTT lists is left with no location
     ([alerts-unplaced-devices.md](alerts-unplaced-devices.md), Behavior 2).
   * A deleted rule's `alert_state` rows are deleted, and its id is removed from every user's
     `muted_rules`. The firing-alerts gauge counts only alerts whose rule still exists.
   * A built-in's new severity applies to its active alerts at once, as both their level and
     their peak, with no event of its own.

### Built-in alerts and settings

8. **Built-in alerts (N2, N3, D8).** Each is on or off, with a severity:
   * `offline`: on or off; severity.
   * `stale`: on or off; severity; a default stale-after (blank: only devices with their own
     stale-after raise it). Off means no device raises it. The default stale-after still sets
     how long panels treat a reading as current and is still shown as a device's default
     stale-after, whether `stale` is on or off.
   * `battery-low`: on or off; severity; the percent; hysteresis; repeat.

   The default repeat (blank: no reminders) applies to `offline`, `stale` and every rule without
   its own.
9. **Limits** (the API refuses values outside them, Threat model 3): durations from 1 minute to
   365 days, except `for`, which may be 0, and a blank repeat or default stale-after; hysteresis
   0 or more; the cap 1 to 1000 per hour; battery percent 1 to 99; a name per `clean_text` in
   `app/src/zbui/text.py` (1 to 60 characters, no control characters); a property 1 to 64
   characters with no control characters; a device that is a known device's id, or the device
   the rule already names, unchanged; an unresolved device from the file 1 to 64 characters with
   no control characters; at most 200 rules. `muted_rules` in `PushPrefs` (`schemas.py`) takes
   up to 210 ids, so a user can mute all 200 rules and the 3 built-ins.
10. **Changing settings.** `GET /api/v1/alerts/settings` (admin) answers the source, the
    built-in settings, the default repeat, the cap and every rule.
    `PATCH /api/v1/alerts/settings` changes any of the built-in settings, the default repeat
    and the cap; a key left out keeps its value. Each request writes one audit row naming the
    keys it changed.

### Rules

11. **Changing rules.** `POST /api/v1/alert-rules` adds a rule, `PUT /api/v1/alert-rules/{id}`
    replaces one, and `DELETE /api/v1/alert-rules/{id}` removes one, admin only.
    * A new rule's id is a slug of its name, given a numeric suffix when it equals a built-in's
      id, another rule's, a rule id in the event history, or a rule id in any user's
      `muted_rules`, so a deleted rule's history and mutes never attach to a new rule, even when
      a page loaded before the deletion writes the old id back. It never changes, so mutes and
      alert states survive a rename.
    * Every change is audited (`alert_rule.add`, `alert_rule.update`, `alert_rule.delete`, and
      `alerts.settings` for Behavior 10), applies to the next reading and the next tick without
      a restart, re-evaluates as in Behavior 7, and sends the `site` event.
    * One alerts lock serializes the switch and every alert write: the check, the stored write
      and its audit row, which commit together or not at all. The switch, a write that names a
      location, and a location delete take the locations lock first and the alerts lock second,
      so a rule never ends up naming a deleted location. Re-evaluation runs inside the write,
      under its locks, as `DeviceSettingsAdmin` (`app/src/zbui/device_settings.py`) and
      `Locations` (`app/src/zbui/layout.py`) call `rescope` inside theirs. Re-evaluation also
      holds the engine's own lock, which nothing else takes, so two started from different
      writes never interleave.
    * The body is validated before the switch is checked: a malformed body answers 422 before
      and after the switch; a valid one answers 409 before it.
12. **What a rule matches.** A rule matches all devices, the devices in one location (and the
    locations inside it), one device, or one device only while it is in one location, as
    `Match` does today. Deleting a location a rule names is refused (409, naming the rules), as
    for file rules today. A rule whose device is no longer known stays, matches nothing, and is
    listed with "device not found" until edited or deleted.
13. **Reading for everyone.** `GET /api/v1/alert-rules` (viewer, for muting) lists the
    built-ins that are on (for the site or, since [alerts-per-device.md](alerts-per-device.md),
    for any device), then the rules with at least one level on, by name, each with its
    highest level that is on as `severity`. `GET /api/v1/site` answers `alerts_source`. The
    `site` event's causes in the `/events` description include alert changes.

### The UI

14. **The Alerts section** on the Admin page, after Features.
    * Before the switch: it says alerts are set in config/zbui.yaml and offers "Manage alerts
      in zbui", which opens a confirmation listing what will be copied, the `unresolved` rules,
      the `adjusted` values, the `dropped` rules, and that the switch is one-way.
    * After it: the built-in alerts, each with an on/off checkbox, a severity select and its
      own fields; the default repeat and the cap; and the rules, each with its name, what it
      matches, its property and its levels, an Edit and a Delete button, and "Add rule".
    * The rule form: name; location (any, or one, from a select); device (any, or one, from a
      select); property (from the numeric properties devices report, with free text allowed);
      direction; each level's checkbox and value; hysteresis; hold ("for"); repeat (blank: the
      default).
    * Delete asks for confirmation. A refused save shows the API's reason next to the form and
      keeps what was typed. Saves show only once the server has confirmed them.
    * Alerts and events show their level, and events their stored title (Behavior 6).
    * The rename dialog (`RenameDevice.svelte`) introduces its list of references with a line
      that covers database alert rules as well as config entries, and
      `DeviceNameOut.name_refs`'s description says the same. `name_refs` is given the
      database's rules rather than reading them itself.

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
   of Behavior 9 (an unknown device included), an unknown severity or direction, or a 201st
   rule: 422, nothing written.
4. A rule naming a location that does not exist: 422.
5. `PUT` or `DELETE` of an unknown rule id, or of a built-in's id: 404.
6. Writes failing the existing CSRF check: 403.

Rule names and properties are rendered as text in the UI and in notifications, never as HTML.
The local suite already runs dependency and secret scanning.

## Acceptance criteria

Criteria 1 to 11 are tests that fail before the change.

1. Before the switch, the engine and the routes behave as today, except that a stored reminder's
   title is "Still active: `<name>`" (Behavior 6). `GET /alerts/import` answers the copy, with a
   `severity: info` file rule as one info level, the built-ins as in Behavior 2, an unknown
   `match.device` in `unresolved`, a rule matching a device and a location kept as both, a
   90-character name and a 2000 cap in `adjusted`, a rule `repeat` and a default `stale_after`
   of 0 copied as blank, and a non-finite threshold and a missing location in `dropped`.
2. `POST /alerts/import` copies everything in one transaction with one audit row; a firing alert
   stays firing at the level it had, and a dropped rule's firing alert resolves; a second switch
   answers 409, and two concurrent switches leave one switch and one audit row; `GET /site`
   answers `alerts_source: database`.
3. After the switch and a restart, a valid change to the file's `alerts` section changes
   nothing, the warning is logged, and every reader in Behavior 3 uses the database's settings.
4. Levels, `above` and `below` each: a value crossing info, then warning, then critical fires
   once and escalates twice, each notifying at its level with its title; a value dropping from
   critical past warning by `hysteresis` in one reading emits one `eased` to info and no push;
   a value dropping straight below every level emits `resolved` alone, at the peak; `for`
   delays only the first firing and is not restarted by an escalation while pending; a level
   that is off is skipped; escalation resets the reminder clock.
5. Built-ins: each one off ends its active alerts (`resolved` for firing ones); blanking the
   default stale-after ends the stale alerts of devices without their own; each severity
   applies at once to level and peak; each battery setting applies; with `stale` off, panels
   and `GET /site` still use the default stale-after.
6. Changes apply without a restart: an added rule fires on the next reading; an edited level
   eases or resolves an active alert as Behavior 7 says; a changed property, or no level on,
   resolves it; a deleted rule's alerts resolve and their rows are gone; the gauge drops.
7. Deleting a location a database rule names is refused; a rule whose device is gone is
   listed as such and matches nothing; a rule write and a location delete run concurrently
   leave no rule naming a missing location; concurrent rule writes both land, each audited; a
   failing audit write leaves nothing changed.
8. `GET /alert-events` returns `escalated` and `eased` events with their titles; push uses the
   alert's level for `min_severity`, urgency and sticky critical, sends nothing for `eased`,
   and applies the cap from the settings in force.
9. `GET /alert-rules` lists the built-ins that are on (for the site or, since
   alerts-per-device.md, for any device) and the rules with a level on, each at its
   highest level; a new rule named like a deleted one that fired, or whose id is still in a
   user's mutes, gets a new id; deleting a rule, and dropping one at the switch, removes it from
   users' mutes; a user can mute every rule and built-in.
10. Each refusal of the Threat model, with a test that fails when the refusing check is
    removed, and 422-before-409 ordering.
11. The Alerts section: the switch and its confirmation; the built-in controls; adding,
    editing and deleting a rule, with a refused save keeping the form; levels shown on alerts
    and events; the rename dialog's heading. Component tests.
12. `docs/api/openapi.json` regenerated; the migration's tests pass on SQLite and TimescaleDB,
    and an `alert_state` row from before the migration reads as the Assumptions say; the
    running app shows a switch, a rule added in the UI firing on a simulated reading and
    escalating, and its deletion.
13. Docs: the `/events` description; the `/alert-rules` route description; the warning
    `Locations.start` logs about the ids alert rules may name; `.env.example`'s line saying
    alert rules live in config/zbui.yaml; `config/zbui.example.yaml`'s comment on `alerts`; the
    README; `docs/architecture.md`; CHANGELOG; and ADR-0018's open question on a rule whose
    device or location is removed (answered by Behavior 12).

## Out of scope

* Acknowledging an alert (D10, N14) and per-device alert control (N9 to N12): the next two
  specs, built on this one.
* Rule order: rules are listed by name.
* Moving `./zbui check`'s checks to the database: setup cannot reach it (ADR-0017).

## Deferred

* Turning `offline` on raises nothing for a device already offline until its next availability
  message ([#161](https://github.com/sjlxndr/zbui/issues/161)); fixed by
  [alerts-per-device.md](alerts-per-device.md), Behavior 7.

## Assumptions

* Rules have three levels, `info` included, though D9 names warning and critical: the site's
  own "Greenhouse humidity high" rule is `info`, and importing it as warning would start
  notifying users whose minimum severity is warning (`DEFAULT_PREFS` in `push.py`).
* Rules live in a new `alert_rules` table (migration `0010`); the built-in settings, the
  default repeat and the cap in one `kv` row, `alerts.settings`, with `alerts.source` for the
  switch. `alert_state` gains `severity` (the alert's level) and `peak` (the highest level it
  reached while firing), both nullable. A null in either reads as the rule's one level for a
  rule (every rule from before the switch has exactly one), and as the built-in's current
  severity for a built-in. The switch writes `severity` for every active alert and `peak` for
  every firing one, so neither null outlives the switch where it means something; a pending
  alert has no peak, and an ok row holds neither.
* `hysteresis` is per rule, as in the file, and applies to every level.
* Out-of-limit file values are clamped or dropped at import rather than refused, so the switch
  never sends an admin back to the terminal; the confirmation lists every one.
* A rule written through the API names a known device by id; only imported rules keep a name
  that matches no device.
* Ending an alert because its rule changed sends `resolved`, as `rescope` does today, so users
  told it started are told it ended.
* Easing does not notify: the alert is still active, and the next escalation or reminder will.
* The section goes on the Admin page, as Features did, until the Site settings page exists.
* The built-in alerts, the default repeat and the cap save together with one "Save alert
  settings" button rather than on each change, as most of them are typed values; the server
  audits only the keys whose values changed.
* A reload on the `site` event keeps unsaved edits in the settings form, so another admin's
  change does not wipe what this admin is typing; the rule list always reloads.
* The Alerts page's history shows each event's level in its badge (`resolved` for a resolved
  one), and its stored title carries the kind.
* `Locations.start`'s warning says the file's locations are ignored once alerts are switched,
  and that they serve only as the ids the file's rules may name before.
* The end-to-end check (criterion 12) runs last in `tests/e2e/test_e2e.py`, as the switch is
  one-way.
* A body of the right shape that names an unknown device or location, or would be the 201st
  rule, answers 409 before the switch: those checks need the area's stored state, so only the
  shape is checked first (Behavior 11).
* `start` rebuilds the engine's rules fresh: before the switch the file's rules were in force,
  but after it they never were, so a restart must not read a rule edited in zbui as changed.
* Downgrading migration `0010` removes `alerts.source` and `alerts.settings`, so the file sets
  alerts again rather than a switched area with no rules.
