# Spec: alert control per device

Status: draft. Builds on [alerts-switch.md](alerts-switch.md) (PR #159) and
[alerts-ack.md](alerts-ack.md) (PR #162), and decision D7 of
[the configurability plan](../plans/configurability.md), which lands with PR #158.

**Audience:** whoever implements or reviews plan items N9 to N12 (step 3 of the configurability
plan) and issue #161. It says what an admin can set for one device, how the engine applies it,
what the API takes and refuses, and what the Device page shows.

**Constraints that pull against each other:**

* C10: a device's own settings (`hidden`, `stale_after`) sit under the device-settings switch,
  rules under the alerts switch, and a per-device change to a rule belongs to both. Resolved:
  per-device alert settings are alert settings, under the alerts switch only (Behavior 1);
  `hidden` and `stale_after` stay where they are.
* N12 asks for a device's own threshold "in place of" a location or site-wide rule, and the
  owner added "this includes disabling the threshold per device". `rules_for` adds every
  matching rule, so a device rule beside a location rule adds a second alert rather than
  replacing it. Resolved: an override changes one rule for one device (Behavior 2), and no
  new device rule is needed to replace a site one.
* A built-in alert turned off site-wide could stay off for every device, or a device could turn
  it on for itself. "In place of" means the device's setting replaces the site's, both ways.
  Resolved: a built-in's override sets on or off either way (Behavior 3).
* The goal asks that a change affecting others be recorded with who made it; turning a device's
  alerts off silences everyone for it. Resolved: every change is audited; none widens what
  others can do, so none asks for confirmation.

## Problem

Every alert setting is site-wide or per rule (alerts-switch.md). For one device an admin can
only hide it, which also takes it out of the UI (N11), or set its stale-after (N10's one
exception). A built-in alert's severity is the same for every device (N9); a built-in alert
cannot be turned off for one device (N10); and a rule matching a location applies to every
device in it at the same levels (N12).

Separately, turning `offline` on raises nothing for a device that is already offline until its
next availability message (issue #161): `AlertEngine.on_availability` is the only place that
raises `offline`, and `AlertEngine.rescope` re-evaluates only alerts that already exist.

## Behavior

1. **The area.** Per-device alert settings are part of the `alerts` area and its switch
   (alerts-switch.md, Behavior 1). Before the switch, there are none, and every write route
   below answers 409 after validating its body, as rule writes do. They are keyed by the
   device's id (IEEE address), apply only to a device in Zigbee2MQTT's device list, and survive
   a rename.
2. **A rule's override for one device.** For a threshold rule that matches the device, an
   admin can set:
   * `on`: false, and the rule does not apply to the device; true, and it applies as it
     matches.
   * `levels`: the three levels, each on or off with a value, ordered as the rule's direction
     requires (alerts-switch.md, Behavior 4), used for this device in place of the rule's.
     Null uses the rule's levels.

   Everything else, the property, direction, hysteresis, hold and repeat, is the rule's.
3. **A built-in alert's override for one device.** For `offline`, `stale` and `battery-low`:
   * `on`: whether the device raises it, in place of the site's setting, either way. For
     `stale`, a device raises it only when it also has a stale-after, its own or the site
     default, as today.
   * `severity`: its severity for this device; null uses the site's.
   * `percent`, for `battery-low` only: its threshold for this device; null uses the site's.

   Hysteresis and repeat stay the site's.
4. **Alerts off for one device (N11).** An admin can turn every alert off for a device while
   it stays visible: the device then matches no rule and raises no built-in, whatever its
   overrides say. Its overrides are kept, and apply again once its alerts are back on.
5. **What applies.** For each device, the engine uses the rules in force with the device's
   overrides applied: a rule with `on` false, or a device with its alerts off, is left out; a
   rule with `levels` is evaluated at those levels; a built-in uses the device's `on`,
   `severity` and `percent` where set. Every reader of a device's rules uses this one answer:
   readings, availability, the tick (stale, pending, reminders), re-evaluation, and the level
   an alert is listed at.
6. **Changes apply at once.** After every change below, the engine re-evaluates active alerts
   as alerts-switch.md, Behavior 7, says, with the device's overrides applied:
   * an alert whose rule no longer applies to the device ends (`resolved` when firing);
   * new levels ease, escalate or resolve it from its last value, with the usual events;
   * a built-in's new severity applies to the alert's level and peak, with no event;
   * a new `percent` re-evaluates `battery-low` from its last value.

   An acknowledgement lasts as alerts-ack.md says: it ends when the alert ends or escalates to
   critical.
7. **An offline device raises `offline` when it is turned on (#161).** Whenever re-evaluation
   runs (at start, and after every change that calls it), every device that is not removed,
   whose last availability is `offline`, for which `offline` applies, and whose `offline`
   alert is not firing, gets one: it fires with a `fired` event and notifies as a new
   `offline` alert does. That covers turning `offline` on for the site or for a device,
   turning a device's alerts back on, and unhiding a device.
8. **When a rule changes.** Deleting a rule deletes every device's override of it. Changing a
   rule's property or direction clears the `levels` of every override of it, keeping their
   `on`, in the same transaction as the rule's own write; the audit row of the rule change
   lists the devices whose levels were cleared. A rule that stops matching a device, by a
   change to the rule or a move of the device, keeps the device's override, which applies
   again if it matches again.
9. **The API.** All admin only.
   * `GET /api/v1/devices/{id}/alerts` answers `off` and, for each rule that applies to the
     device or that it holds an override of: the rule's `id`, `name`, `kind`, `property` and
     `direction`; `applies` (whether it matches the device); `site`, the values the device
     would use with no override (`on`, and `severity` and `percent` for a built-in, or
     `levels` for a rule); and `override`, the device's own (`on`, `severity`, `percent`,
     `levels`), or null. The built-ins come first, then the rules by name.
   * `PATCH /api/v1/devices/{id}/alerts` with `{"off": true|false}` turns the device's alerts
     off or on. Audited as `device.alerts`, with the detail `{"off": ...}`, when the value
     changes.
   * `PUT /api/v1/devices/{id}/alerts/{rule_id}` with `{"on", "severity", "percent",
     "levels"}` sets the device's override of that rule; `on` is required and the others
     default to null. Audited as `alert_override.set`, target `<device id>|<rule id>`, the
     detail the override as stored.
   * `DELETE /api/v1/devices/{id}/alerts/{rule_id}` removes it, so the device uses the site's
     setting. Audited as `alert_override.delete`.
   * Each answers the device's alerts as `GET` does (`DELETE` answers 204), sends the `site`
     event, and writes its change and audit row in one transaction under the alerts lock,
     with re-evaluation inside it, as rule writes do (alerts-switch.md, Behavior 11).
10. **The UI.** On the Device page, for an admin, a device in Zigbee2MQTT's device list and
    alerts managed in zbui, an **Alerts** section after Settings:
    * A checkbox "Raise alerts for this device", which saves when changed.
    * Each rule `GET` lists as applying, built-ins first, as a group headed by its name, with
      the site's values in one line ("Site: on, warning" or "Site: warning above 30, critical
      above 35"), a checkbox "Own setting for this device", and, when it is checked, the
      override's fields: "On" and, for a built-in, a severity select ("Site's" or a severity)
      and for `battery-low` a percent; for a rule, each level's checkbox and value. **Save**
      stores the override; unchecking "Own setting for this device" and saving removes it.
    * Overrides of rules that no longer match the device are listed under "Rules that no
      longer match", each with a **Remove** button.
    * A refused save shows the API's reason next to its group and keeps what was typed;
      changes show only once the server has confirmed them, are announced in a status region,
      and the section reloads on the `site` event without losing an unsaved edit.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the four new routes.
A change silences or re-levels one device's alerts for every user, so it affects others; rule
ids and device ids arrive in the path.

**Refused**, checked in this order:

1. Any of the routes without the CSRF header: 403 (`SecurityMiddleware` in
   `app/src/zbui/api/security.py`).
2. A viewer or operator: 403, nothing written.
3. A body with an unknown key, a missing or non-boolean `on` or `off`, an unknown severity, a
   `percent` outside 1 to 99 or not a finite number, or levels with a non-finite value or an
   on level without one: 422, nothing written.
4. Before the switch: 409, nothing written.
5. An unknown device: 404. A device not in Zigbee2MQTT's device list: 409.
6. `PUT` naming a rule id that is neither a rule nor a built-in: 404. `PUT` of a rule that
   does not match the device: 409. `DELETE` of an override the device does not hold: 404.
7. A field of the wrong kind (`levels` for a built-in, `severity` for a rule, `percent` for
   anything but `battery-low`), or levels that are on but not ordered for the rule's
   direction: 422, nothing written.

Rule names and device labels are rendered as text, never HTML. The local suite already runs
dependency and secret scanning.

## Acceptance criteria

Criteria 1 to 8 are tests that fail before the change.

1. A rule's override: `on` false ends the device's active alert of it (`resolved`) and stops
   it firing on later readings, while other devices still fire; own levels fire, escalate and
   ease the device at those levels while other devices use the rule's; removing the override
   re-evaluates at the rule's levels.
2. A built-in's override: `offline` off for one device raises nothing on its offline message;
   `offline` on for one device with the site's off raises it; a severity applies to level and
   peak at once; `battery-low` fires at the device's percent; `stale` off for one device
   raises nothing at the tick.
3. Alerts off for a device: its active alerts end, it raises nothing, it stays in
   `GET /devices`; back on, its overrides apply again.
4. #161: with `offline` off, a device goes offline; turning `offline` on (site, and device
   override) fires its `offline` alert at once with a pushed `fired` event; a restart with the
   device still offline and the alert already firing fires nothing new.
5. A rule change: deleting a rule deletes its overrides; changing its direction or property
   clears their levels and keeps `on`, with the devices in the audit detail; a device moved out
   of a rule's location keeps its override, listed with `applies: false`.
6. `GET /devices/{id}/alerts` answers the built-ins, then the matching rules by name, with
   `site` and `override`; each write is audited as Behavior 9 says, in one transaction with its
   change, and sends `site`; an unchanged `off` writes no audit row.
7. Each refusal of the Threat model, with a test that fails when its check is removed, and the
   order of the list.
8. The UI: the checkbox; a built-in's and a rule's override saved and removed; the site line;
   "Rules that no longer match" with Remove; a refused save keeping its fields and showing its
   reason; the announcement; nothing for a viewer, an operator, or before the switch.
   Component tests.
9. `docs/api/openapi.json` regenerated; the migration's tests pass on SQLite and TimescaleDB;
   the running app shows a device's override saved and a device's alerts turned off;
   CHANGELOG, README and `docs/architecture.md` (section 6) describe it; alerts-switch.md's
   Deferred entry for #161 points here.

## Out of scope

* Showing viewers or operators that a device's alerts are off or overridden.
* A device rule that replaces a location rule by itself; Behavior 2's override does that job.
* Per-device hysteresis, hold or repeat.
* Moving `hidden` or `stale_after` into the alerts area.

## Deferred

* Listing, on a rule in the Admin page's Alerts section, which devices override it.

## Assumptions

* Per-device alert settings live in a new table, `device_alerts` (migration `0011`): one row
  per device holding `off` and its overrides as JSON keyed by rule id. A row with `off` false
  and no overrides is deleted.
* The routes need the admin role, as rules and device settings do.
* An override can be set only for a rule that matches the device now; one that stops matching
  is kept rather than deleted, so moving a device out of a location and back keeps its
  settings.
* Snoozing one device's alert is acknowledging it (alerts-ack.md); D10 rejected a per-user
  snooze.
* An override of `on` true for a rule changes nothing while the rule matches; it is accepted so
  the UI can store levels without a second field.
* Raising `offline` at re-evaluation reads the availability the registry already holds
  (`Device.availability`), which is stored and survives a restart.
