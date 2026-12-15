# Spec: an alert when a device does not follow its automation

Status: implemented (PR #321) (issue #317).

Builds on [scheduled-events.md](scheduled-events.md), whose Behavior 10 exposes `trying_since`
and `tries`, and implements the alert that
[ADR-0034](../adr/0034-scheduled-events-and-sends-that-keep-trying.md) names. Amends
[alerts-switch.md](alerts-switch.md), [alerts-per-device.md](alerts-per-device.md),
[alerts-unplaced-devices.md](alerts-unplaced-devices.md) and [user-prefs.md](user-prefs.md) (a
fifth built-in alert), and [scheduled-events.md](scheduled-events.md) (its Out of scope line for
this alert).

## Requirements as stated by the owner

* "If an on/off command is sent but not honored it should be sent again, maybe with an alert if
  it fails a certain number of times or for a certain period of time" (2026-12-14).
* ADR-0034 chose a time over a count: the count of tries in a given time depends on the
  back-off and the device.

## Audience

The owner, who wants to hear when a light or heater is not doing what its automation asks;
whoever builds it; the gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* **A new built-in has settings, and the stored settings are strict.** `AlertSettings` in
  `alert_config.py` forbids unknown keys, and every save stores the whole model, so a field added
  there would stop the previous color starting after a `cutover` back (ADR-0032). The alert's
  settings live under a `kv` key of their own, `alerts.not_followed`, which the previous color
  never reads (Behavior 2).
* **Tries and holds live in memory; alerts are stored.** A restart forgets `trying_since` and
  every rule's hold progress, while a firing alert and its acknowledgement survive in
  `alert_state`. Resolving from "no output is trying", or from "the output wants nothing" while
  a hold starts over, would resolve firing alerts at each start. An output's evaluation resolves
  the alert only when it finds the device holding the value or nothing asked of it, where a rule
  whose condition is met but whose hold is not counts as asking (Behaviors 7 and 8); the other
  ends are events too (a device removed or hidden, an output deleted, the rule turned off).
* **An offline device is already alerted.** Time not following runs on while the device is
  quiet. The alert fires only when a try has had its full wait and the device still did not
  follow, so a device back from quiet gets a fresh try first (Behavior 6).
* **Alerts are keyed by rule and device; outputs by device and property.** A device with two
  on/off outputs has one alert, whose fire push names the output that fired it (Behavior 6).
* **The issue asks that a restart neither resolve nor re-fire the alert; a hand switch pauses
  the output.** A hand switch, a rule that stops holding and control turned off all leave the
  automation asking nothing, and the alert resolves: it reports that an automation is waiting on
  the device, and none is (Behavior 7). A restart is not one of those, by the hold rule above,
  except for a device with a second output not following (Assumptions).

## Terms

* **Wanted value**: the value an output's status asks for (automations.md, scheduled-events.md
  Behavior 8); none while idle, paused or with control off.
* **Asking**: an output with a wanted value, or with a rule whose condition the sensor's latest
  stored reading meets while its hold has not run (a restart starts every hold over).
* **Not following**: an output whose wanted value the device does not hold, with `trying_since`
  set (scheduled-events.md Behavior 10). `trying_since` is set when a try is due, before it is
  sent, so a try whose publish fails counts: the device has not followed either way.
* **A try has had its wait**: at an evaluation of an output, the latest try was for the value
  still wanted, the back-off after it (scheduled-events.md Behavior 9) has run out, and the device
  still does not hold the value; it is the evaluation that sends the next try.

## Behavior

### The rule

1. A fifth built-in alert rule, id `automation-not-followed`, kind `automation`, named "Device
   not following its automation". It reminds on the site's default `repeat`, like `offline`.
   `automation-not-followed` joins `BUILTIN_RULE_IDS`, so a file rule may not use that id and a
   rule added in Sensable is never given it.

### Settings

2. Its settings are `on` (default on), `severity` (`info`, `warning` or `critical`, default
   `warning`) and `after`, a duration from 1 minute to 365 days (default 10 minutes), held in
   the `kv` row `alerts.not_followed`. With no row, the defaults hold. `AlertConfig` holds them,
   read at start by `AlertConfigAdmin.start` beside `alerts.settings`.
3. `GET /alerts/settings` answers them as `not_followed` beside `settings`. `PATCH
   /alerts/settings` takes `not_followed` (a whole object, strict like the others, or left out).
   When it differs from what is held, the row and an `alerts.settings` audit row naming
   `not_followed` are written in one transaction, and the engine re-evaluates as for any settings
   change; when it does not, nothing is written. A `PATCH` changing both writes one audit row
   naming every changed key. `not_followed: null` answers 422, as a null does for the other
   built-ins' keys. `alerts.settings` keeps its shape.
4. Before the switch to alerts managed in Sensable (alerts-switch.md), the defaults hold and
   cannot be changed: `PATCH` answers 409 as for every setting, and muting the rule is the only
   way out. The file has no key for this alert, and the switch writes no row for it.
5. The Alerts settings page, once alerts are managed in Sensable, shows a group "Device not
   following its automation": On, Severity and After, a required duration, with the hint "It
   fires at the first retry after this time." Each field has a label tied to it, as the other
   groups' do.

### Firing and resolving

6. **Fire.** At an evaluation where a try has had its wait, the automation engine passes the
   output's device, property and `trying_since` to the alert engine. The alert fires, once, when
   the rule is on for the device (site, device `off` and override), the device is not removed,
   hidden or unplaced, the alert is not already firing, and `trying_since` is at least `after`
   ago. No try is evaluated while the device is quiet, hidden, disconnected or awaiting a
   pending command; a device back from quiet is sent a fresh try at once (scheduled-events.md
   Behavior 9), and only that try's wait can fire the alert. The event the engine stores reads as
   every alert's does (its title from the rule's name, its body the device's label); the live
   `alert` event and the push carry the property, from a copy of the rule made for the firing.
   The push body reads "{where}: {property} has not followed its automation", with `where` as
   `render` builds it for every built-in (the device's label, then its location in parentheses).
   A reminder reads "{where} has still not followed its automation".
7. **Resolve.** An evaluation of an output that finds the device holding the wanted value, or the
   output not asking (Terms), or the device removed, and the deletion of an output (after it is
   taken from the engine's outputs), tell the alert engine. It resolves a firing alert of that
   device when no other output of the device is not following (the automation engine answers
   that). The push body reads "{where}: no automation is waiting on it now". Another output of
   the device whose try's wait runs out while the alert fires adds no event, and a wanted value
   that changes to another the device does not hold resolves nothing.
8. **Restart.** A firing alert, its acknowledgement and its last notification survive a restart,
   as every alert's do. The start's evaluation, before any transport connects, sends nothing and
   fires nothing; it resolves the alert only by Behavior 7, so an output whose rule's hold starts
   over is still asking and keeps it firing. If the device still does not follow, the restarted
   tries' `trying_since` must again pass `after` before anything could fire, which a firing
   alert ignores.
9. **Gates.** As for every built-in (alerts-per-device.md, alerts-unplaced-devices.md): a hidden
   device's alert ends with `resolved`, an unplaced one's ends silently, and turning the rule off
   for the site or the device ends it with `resolved`, through `rescope`. Turning it on, or
   showing or placing the device, does not fire it at once: the next try's wait does, within the
   back-off's longest step (30 minutes).

### Per device

10. `GET /devices/{id}/alerts` lists `automation-not-followed` after `firmware-update` for a
    device that is the output of an automation, and only then; its `site` entry carries `on` and
    `severity`. `PUT /devices/{id}/alerts/automation-not-followed` takes `on` and `severity`;
    `levels` is refused as for every built-in, and `percent` as for every built-in but
    `battery-low`. The rule on a device that is no automation's output answers 409 "This device
    is not the output of an automation". No per-device `after`.
11. The device's Alerts section shows it as a plain on/off with severity, as it shows `offline`.

### Where the built-in is named

12. The places a built-in is named, each of which the change touches: `BUILTIN_RULE_IDS` and
    `ThresholdRule.id`'s description in `config.py` (and so `config/sensable.schema.json`), and
    the comment naming the ids in `config/sensable.example.yaml`; `Kind`, `reload`'s built-ins,
    `_site_on` (which today answers `battery_low.on` for any id it does not name),
    `_builtin_on`'s docstring and `rescope`'s list of built-in kinds in `alerts.py`; `render` in
    `push.py`; `_listed`, `device_view` and `_check_override` in `alert_config.py`;
    `DeviceAlertRuleOut.kind` in `api/schemas.py`; `DeviceAlertRule.kind` in
    `web/src/lib/types.ts`; `AlertsAdmin.svelte`. `tick`'s reminder after an acknowledgement runs
    out skips by kind only `firmware`, so this alert reminds then as the others do, unchanged.
    The settings pass through `AlertsOut`, `alerts_out`, `AlertSettingsIn` and its `_not_null`,
    and `update_settings`; on the web, `AlertsConfig` in `types.ts` gains `not_followed` beside
    `settings`, and so does the body `saveSettings` sends.
    `listed_rules`, and so `GET /alert-rules` and the mute list, list the rule whenever it is on.
    Whether a device is an output reaches `_listed` through a hook set once the automation
    engine exists, false until then, as `firmware_offered` does.

## Storage

The `kv` row `alerts.not_followed`, a JSON object `{on, severity, after}` with `after` written as
every stored duration is. No migration. The previous color ignores the row, an `alert_state` or
`alert_events` row of an unknown rule, a device override keyed by an unknown rule and an unknown
id in a user's muted rules (each read only for the rules it knows). An alert firing at a
`cutover` back stays firing, unreminded, until a color that knows it runs again.

## Scope

### In scope

Acceptance criteria:

1. **The rule**: a file rule with the id `automation-not-followed` is refused; a rule added in
   Sensable named "Automation not followed" is given another id; a firing alert sends a reminder
   once the site's default `repeat` has passed since its last notification, and one when an
   acknowledgement's time runs out with nothing pushed since; `GET /alert-rules` lists it.
2. **Settings**: with no row, `GET /alerts/settings` answers `not_followed` as
   `{on: true, severity: "warning", after: "10m"}`; a `PATCH` of `{on: false, severity:
   "critical", after: "30m"}` answers it, writes the `alerts.not_followed` row and one
   `alerts.settings` audit row, and leaves `alerts.settings` without a `not_followed` key; the
   same `PATCH` again writes no audit row; before the switch it answers 409, and the switch
   writes no row; `after` under 1 minute, an unknown key in `not_followed` and a non-boolean `on`
   answer 422, as does `not_followed: null`; a viewer's `PATCH` answers 403; a `PATCH` changing
   `repeat` and `not_followed` writes one audit row.
3. **Rollback**: the stored `alerts.settings` after that `PATCH` validates as the current
   `AlertSettings` model (the test reads the row back through `AlertSettings.model_validate`).
4. **Fire**: an output whose device does not follow fires `automation-not-followed` at the first
   evaluation, after `after`, where the latest try has had its wait, and not at an evaluation
   before then; with the rule off, the device hidden, unplaced, removed, its alerts off or its
   override `on: false`, nothing fires; a try whose publish fails counts.
5. **Back from quiet**: a device quiet past `after` is sent a fresh try when it reports, and the
   alert does not fire until that try has had its wait.
6. **Resolve**: the device reporting the wanted value resolves it; the output going idle, paused
   by a hand switch, or with control off resolves it; the device removed resolves it; deleting
   the output resolves it; a second output of the device still not following keeps it firing,
   and its own try's wait adds no event; a change of wanted value the device does not hold keeps
   it firing.
7. **Gates**: hiding the device ends a firing alert with `resolved`, leaving it unplaced ends it
   with no event, and turning the rule off ends it with `resolved`; turning the rule back on for a
   device still not following fires nothing until the next try's wait.
8. **Restart**: a firing, acknowledged alert loaded at start is still firing and acknowledged
   after the start's evaluation, with no event added, both for a device that still does not
   follow and for an output whose rule's condition is met on the stored reading with a hold not
   yet run; the first resolves when the device then reports the wanted value, the second when the
   sensor reports a value that no longer meets the condition.
9. **Push**: `render` gives the fire, reminder and resolve bodies in Behaviors 6 and 7, with the
   device's location in parentheses.
10. **Per device**: the rule is listed for an output's device after `firmware-update` and not
    for another device; `PUT` of `on: false` on an output's device stops it firing; `PUT` on
    another device answers 409; `percent` and `levels` answer 422.
11. **UI**: the Alerts settings page saves the group's three fields in the `PATCH` body's
    `not_followed`, each field reachable by its label, After required and followed by its hint;
    the device's Alerts section shows the rule with an on/off and a severity, and no other
    field.
12. **Docs**: `docs/api/openapi.json` and `config/sensable.schema.json` regenerated;
    `config/sensable.example.yaml`'s comment, `docs/architecture.md`'s list of built-in alerts and
    `CHANGELOG.md` name the alert.

### Out of scope

* A count of tries as the trigger (ADR-0034).
* A per-device `after`.
* Alerting on a hand-sent command that is not followed; only automation sends try again.
* Naming every output that does not follow in one alert, or the output in a reminder.
* A `not_followed` key in `config/sensable.yaml`.
* Firing at once when the rule is turned on or the device shown or placed (Behavior 9).

### Deferred

None.

## Threat model

No new boundary. The settings come from an admin through the existing `PATCH /alerts/settings`,
validated by the same strict models (refusals in criterion 2). The property a push names is a
device's property key, which the device page and threshold alerts already show.

## Assumptions

* On by default: the owner asked for the alert, unlike the firmware one, which nobody had asked
  to hear about.
* Warning by default, the severity `offline` and `stale` have on the owner's site (read from its
  stored `alerts.settings`).
* Ten minutes by default (issue #317): the back-off's tries at 0, 1, 3, 7 and 15 minutes mean the
  first chance to fire is at 15 minutes, which is why the After hint says it fires at the first
  retry after that time.
* A hand switch resolves the alert: the owner has taken the device over, and the automation asks
  nothing until its pause ends.
* A rule that flaps resolves and re-fires the alert at most once per `after`.
* "Not following" for another output of the same device reads `trying_since`, so an output whose
  first try is not yet due (just after a restart or a change of wanted value) does not hold the
  alert open: on a device with two outputs, one following then resolves it while the other has
  yet to be tried again, and the other fires it again after `after`.
* An output whose rule's condition is met with its hold not yet run is asking, so after a restart
  a firing alert stays until that sensor next reports, however long that takes.
* The reminder and resolve bodies name no output: the alert's stored state does not keep which
  one fired it, and keeping it would take a migration for the wording of a reminder.
