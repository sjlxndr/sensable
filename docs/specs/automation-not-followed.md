# Spec: an alert when a device does not follow its automation

Status: draft (issue #317).

Builds on [scheduled-events.md](scheduled-events.md), whose Behavior 10 exposes `trying_since`
and `tries`, and implements the alert that
[ADR-0034](../adr/0034-scheduled-events-and-sends-that-keep-trying.md) names. Amends
[alerts-switch.md](alerts-switch.md), [alerts-per-device.md](alerts-per-device.md) and
[alerts-unplaced-devices.md](alerts-unplaced-devices.md) (a fifth built-in alert), and
[scheduled-events.md](scheduled-events.md) (its Out of scope line for this alert).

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
* **Tries live in memory; alerts are stored.** A restart forgets `trying_since`, while a firing
  alert and its acknowledgement survive in `alert_state`. Resolving from "no output is trying"
  would resolve every firing alert at each start. The alert resolves only on an event, a device
  that holds the wanted value or an output that wants nothing, never from the absence of tries
  (Behaviors 7 and 8).
* **An offline device is already alerted.** Time not following runs on while the device is
  quiet. The alert fires only when a try has had its full wait and the device still did not
  follow, so a device back from quiet gets a fresh try first (Behavior 5).
* **Alerts are keyed by rule and device; outputs by device and property.** A device with two
  on/off outputs has one alert, naming the output that fired it (Behavior 6).

## Terms

* **Not following**: an output whose wanted value the device does not hold, and to which the
  engine has sent at least one try for that value (`trying_since` set, scheduled-events.md
  Behavior 10).
* **A try has had its wait**: the back-off after the latest try (scheduled-events.md Behavior 9)
  has run out and the device still does not hold the value, at the evaluation that would send
  the next try.

## Behavior

### The rule

1. A fifth built-in alert rule, id `automation-not-followed`, kind `automation`, named "Device
   not following its automation". It reminds on the site's default `repeat`, like `offline`.
   `automation-not-followed` joins `BUILTIN_RULE_IDS`, so no threshold rule may take that id.

### Settings

2. Its settings are `on` (default on), `severity` (`info`, `warning` or `critical`, default
   `warning`) and `after`, a duration from 1 minute to 365 days (default 10 minutes), held in
   the `kv` row `alerts.not_followed`. With no row, the defaults hold. `GET /alerts/settings`
   answers them as `not_followed` beside `settings`; `PATCH /alerts/settings` takes
   `not_followed` (a whole object, or left out), stores the row, audits `alerts.settings` with
   the changed object, and re-evaluates as any settings change does. `alerts.settings` keeps its
   shape.
3. Before the switch to alerts managed in Sensable (alerts-switch.md), the defaults hold and
   cannot be changed: `PATCH` answers 409 as it does for every setting. The file has no key for
   this alert. The switch stores nothing for it, so the defaults carry over.
4. The Alerts settings page shows a group "Device not following its automation": On, Severity
   and "After" (a duration field like Stale's), saved with the other settings. The switch
   dialog's preview of the settings it will copy lists "Device not following its automation: on,
   warning, after 10m".

### Firing and resolving

5. **Fire.** At the evaluation where a try has had its wait, the automation engine passes the
   output's device, property and `trying_since` to the alert engine. The alert fires, once, when
   the rule is on for the device, the device is not removed, hidden or unplaced, the alert is not
   already firing, and `trying_since` is at least `after` ago. A try's wait is never had while
   the device is quiet, hidden, disconnected or awaiting a pending command, since no try is
   evaluated then; a device back from quiet is sent a fresh try at once (scheduled-events.md
   Behavior 9), and only that try's wait running out can fire the alert.
6. **What it names.** The alert's event and push name the output that fired it: the push body
   reads "{where}: {property} has not followed its automation", with `where` as `render` builds
   it for every built-in (the device's label, then its location in parentheses). A reminder
   reads "{where} has still not followed its automation": the stored state does not keep which
   output fired it. Another output of the same device that does not follow while the alert fires
   adds no event.
7. **Resolve.** Every evaluation of an output that finds the device holding the wanted value, or
   the output wanting nothing (idle, paused, control off), and every deletion of an output, tells
   the alert engine, which resolves a firing alert of that device when no other output of the
   device is not following. The push body reads "{where} is following its automation again". A
   wanted value that changes to another the device does not hold resolves nothing.
8. **Restart.** A firing alert, its acknowledgement and its last notification survive a restart,
   as every alert's do. Nothing at start resolves or re-fires it: it resolves at the first
   evaluation that finds the device following or the output wanting nothing (Behavior 7), and if
   the device still does not follow, the restarted tries' `trying_since` must again pass `after`
   before anything could fire, which a firing alert ignores.
9. **Gates.** As for every built-in (alerts-per-device.md, alerts-unplaced-devices.md): the
   site's `on`, the device's own `off` and its override's `on`; a hidden device's alert ends with
   `resolved`, an unplaced one's ends silently; turning the rule off ends it with `resolved`.
   These come from the engine's shared paths (`_builtin_on`, `_quiet`, `rescope`).

### Per device

10. `GET /devices/{id}/alerts` lists `automation-not-followed` after `firmware-update`, for a
    device that is the output of an automation, and only then.
    `PUT /devices/{id}/alerts/automation-not-followed` takes `on` and `severity`; `levels` is
    refused as for every built-in, and `percent` as for every built-in but `battery-low`. The
    rule on a device that is no automation's output answers 409 "This device is not the output
    of an automation". No per-device `after`.
11. The device's Alerts section shows it as a plain on/off with severity, as it shows `offline`.

## Storage

The `kv` row `alerts.not_followed`, a JSON object `{on, severity, after}` with `after` written as
every stored duration is. No migration. The previous color ignores the row, an
`alert_state` or `alert_events` row of an unknown rule, a device override keyed by an unknown rule
and an unknown id in a user's muted rules (each read only for the rules it knows).

## Scope

### In scope

Acceptance criteria:

1. **The rule**: a threshold rule with the id `automation-not-followed` is refused, as the
   other built-ins' ids are; a firing alert sends a reminder once the site's default `repeat`
   has passed since its last notification.
2. **Settings**: with no row, `GET /alerts/settings` answers `not_followed` as
   `{on: true, severity: "warning", after: "10m"}`; a `PATCH` storing `{on: false, severity:
   "critical", after: "30m"}` answers it, writes the `alerts.not_followed` row and one
   `alerts.settings` audit row, and leaves `alerts.settings` without a `not_followed` key; before
   the switch it answers 409; `after` under 1 minute answers 422.
3. **Rollback**: the stored `alerts.settings` after that `PATCH` still validates as the current
   `AlertSettings` model with no added field (the test reads the row back through
   `AlertSettings.model_validate`).
4. **Fire**: an output whose device does not follow fires `automation-not-followed` at the first
   evaluation, after `after`, where the latest try has had its wait, and not at an evaluation
   before then; with the rule off, the device hidden, its alerts off or its override `on: false`,
   nothing fires.
5. **Back from quiet**: a device quiet past `after` is sent a fresh try when it reports, and the
   alert does not fire until that try has had its wait.
6. **Resolve**: the device reporting the wanted value resolves it; the output going idle or
   paused resolves it; deleting the output resolves it; a second output of the device still not
   following keeps it firing, and its own try's wait running out adds no event; a change of
   wanted value the device does not hold keeps it firing.
7. **Restart**: a firing, acknowledged alert loaded at start is still firing and acknowledged
   after the start's evaluation of a device that still does not follow, with no event added, and
   resolves when the device then reports the wanted value.
8. **Push**: `render` gives the fire, reminder and resolve bodies in Behaviors 6 and 7, with the
   device's location in parentheses.
9. **Per device**: the rule is listed for an output's device after `firmware-update` and not for
   another device; `PUT` of `on: false` on an output's device stops it firing; `PUT` on another
   device answers 409; `percent` and `levels` answer 422.
10. **UI**: the Alerts settings page saves the group's three fields in the `PATCH` body's
    `not_followed`, and the switch dialog's preview lists the line in Behavior 4; the device's
    Alerts section shows the rule with an on/off and a severity, and no other field.

### Out of scope

* A count of tries as the trigger (ADR-0034).
* A per-device `after`.
* Alerting on a hand-sent command that is not followed; only automation sends try again.
* Naming every output that does not follow in one alert.
* A `not_followed` key in `config/sensable.yaml`.

### Deferred

None.

## Threat model

No new boundary. The settings come from an admin through the existing `PATCH /alerts/settings`,
validated by the same strict models; the alert reads only the engine's own state.

## Assumptions

* On by default: the owner asked for the alert, unlike the firmware one, which nobody had asked
  to hear about.
* Warning by default, the severity `offline` and `stale` have on the owner's site.
* Ten minutes by default (issue #317): the back-off's tries at 0, 1, 3, 7 and 15 minutes mean the
  first chance to fire is at 15 minutes.
* "Not following" for another output of the same device reads `trying_since`, so in the
  seconds after a restart before that output's first try, it does not hold the alert open.
* The reminder and resolve bodies name no output: the alert's stored state does not keep which
  one fired it, and keeping it would take a migration for the wording of a reminder.
