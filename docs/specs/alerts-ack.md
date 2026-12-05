# Spec: acknowledging an alert for the whole site

Status: draft. Builds on [alerts-switch.md](alerts-switch.md) (PR #159) and decision D10 of
[the configurability plan](../plans/configurability.md) (PR #158).

**Audience:** whoever implements or reviews plan item N14 (step 3 of the configurability plan),
and whoever later adds per-device alert control (N9 to N12) beside it. It says what
acknowledging does to an alert's notifications, what the API takes and refuses, and what users
see.

**Constraints that pull against each other:**

* D10 stops reminders "for everyone" yet says the alert "notifies again when it escalates to
  critical". An escalation below critical is a notification too (alerts-switch.md, Behavior 6).
  Resolved here: while acknowledged, an escalation below critical is stored and shown but not
  pushed (Behavior 3).
* D10 says the alert shows who acknowledged it only "when more than one user can see alerts",
  while every change that affects others is audited with its actor. Resolved: the audit row
  always names the actor; only what the API answers to users hides it (Behavior 5).
* Whether more than one user can see alerts depends on the site's users, which today come only
  from `auth.users` in the file (C2) and change with a restart, while plan row S4 and D4 move
  viewers and operators into zbui later. Resolved: the count is taken from wherever the site's
  users come from at the time of the request, which is the file until S4 lands.

## Problem

An active alert re-notifies everyone at its `repeat` until its condition clears
(`AlertEngine.tick` in `app/src/zbui/alerts.py`). Someone who is already handling it, such as
a heater someone has gone to fix, cannot stop the reminders, and nobody else can see that it is
being handled. Muting (`muted_rules`, `muted_locations`) is per user and hides the whole rule.

## Behavior

1. **Acknowledging.** `POST /api/v1/alerts/ack` with `{"rule_id", "device_id", "for"}`
   acknowledges the firing alert of that rule and device, for the whole site. `for` is a
   duration from 1 minute to 365 days, or null for "until it clears". It needs the operator
   role. It stores who acknowledged it, when, and until when, on the alert's `alert_state`
   row, writes an audit row (`alert.ack`, the target `<rule id>|<device id>`, the detail
   `{"for": ...}`), and sends the `alert` event so open pages refetch `/alerts`.
   Acknowledging an acknowledged alert replaces its acknowledgement. Only a firing alert can be
   acknowledged: a pending one, or no alert, answers 404.
2. **Withdrawing it.** `DELETE /api/v1/alerts/ack` with `{"rule_id", "device_id"}` (operator)
   clears the acknowledgement, audited as `alert.unack`. Reminders resume on their usual clock:
   one is due at once if `repeat` has passed since the last notification. An alert that is not
   acknowledged answers 404.
3. **While acknowledged:**
   * No reminders, for anyone.
   * An escalation to critical ends the acknowledgement and notifies as any escalation does.
   * An escalation to a level below critical is stored and shown, and not pushed.
   * Easing is unchanged (never pushed).
   * Resolving ends the acknowledgement and notifies as it does today. A later breach is a new
     alert, not acknowledged.
4. **When the time runs out.** At the first tick after `until` while the alert still fires, the
   acknowledgement ends and a `reminder` is emitted and pushed ("Still active: `<name>`"),
   which restarts the reminder clock.
5. **What users see.** `GET /api/v1/alerts` answers `acknowledged` on each alert: null, or
   `{"at", "until", "by"}`, where `until` is null for "until it clears" and `by` is the
   acknowledger's email when `auth.users` lists more than one user, and null otherwise.
6. **Across changes.** An acknowledgement lives on the alert's state row, so it survives a
   restart, and re-evaluation (`AlertEngine.rescope`) keeps it while the alert keeps firing.
   Whatever ends the alert ends it.
7. **The UI.**
   * On the Alerts page, each firing alert that is not acknowledged has, for an operator or
     admin, an **Acknowledge** button with a select beside it: until it clears (the
     default), 1 hour, 4 hours, 1 day.
   * An acknowledged alert shows "Acknowledged `<time>`", then " by `<email>`" when the API
     answers `by`, then ", until `<time>`" when it has an end, and an operator or admin sees
     **Withdraw acknowledgement**.
   * The dashboard banner and the Alerts badge in the navigation count only firing alerts that
     are not acknowledged.
   * A refused request shows the API's reason; changes show only once the server has
     confirmed them.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the two new routes.
An acknowledgement silences reminders for every user, so it is a change that affects others.

**Refused:**

1. A viewer calling either route: 403, nothing written.
2. Either route without the CSRF header: 403.
3. A body with an unknown key, a missing `rule_id` or `device_id`, or a `for` that is not a
   duration from 1 minute to 365 days or null: 422, nothing written.
4. Acknowledging an alert that is not firing, or withdrawing one that is not acknowledged: 404.

The acknowledger's email is shown only to users of the same site, and only when the site has
more than one user.

## Acceptance criteria

Criteria 1 to 7 are tests that fail before the change.

1. An operator acknowledges a firing alert until it clears: no reminder at any later tick, an
   `alert.ack` audit row naming them, and `GET /alerts` shows the acknowledgement with `by` on
   a two-user site and without it on a one-user site.
2. Acknowledged for 1 hour: no reminder before the hour; at the first tick after it, one
   `reminder` that is pushed, and the alert is no longer acknowledged.
3. While acknowledged: an escalation to warning is stored and not pushed; an escalation to
   critical is pushed and ends the acknowledgement; resolving ends it, and the next breach
   fires unacknowledged.
4. Withdrawing: audited, and a reminder is due at once when `repeat` has passed.
5. An acknowledgement survives a restart and a rule edit that keeps the alert firing, and ends
   with an edit that ends the alert.
6. Each refusal of the Threat model, with a test that fails when its check is removed.
7. The UI: the Acknowledge button and select for an operator and none for a viewer; the
   acknowledged line with and without `by`; Withdraw; the banner and the navigation badge
   counting unacknowledged alerts only. Component tests.
8. `docs/api/openapi.json` regenerated; the migration's tests pass on SQLite and TimescaleDB;
   the running app shows an alert acknowledged and withdrawn; CHANGELOG, README and
   `docs/architecture.md` (section 6) describe acknowledging.

## Out of scope

* A per-user snooze, rejected by D10.
* Acknowledging from a push notification's action button.
* Per-device alert control (N9 to N12): the next spec.
* Acknowledging a pending alert.

## Deferred

None yet.

## Assumptions

* Acknowledging needs the operator role, as device control does: viewers read, and an
  acknowledgement silences everyone.
* The acknowledgement lives in three nullable `alert_state` columns, `acked_by`, `acked_at`
  and `acked_until` (migration `0010`), as the alert's level does, rather than in a table of
  its own: there is at most one per alert, and it ends with the alert.
* No new event kinds: the audit log records who acknowledged and withdrew, and the history
  already shows the `reminder` that ends a timed acknowledgement.
* "Can see alerts" counts the site's users, today those in `auth.users`: every user has at
  least the viewer role, and every role sees the Alerts page.
* The routes take the rule and device in the body rather than the path, as a rule id and a
  device id together make an awkward path.
* The durations offered are 1 hour, 4 hours and 1 day; the API takes any duration in its limits.
