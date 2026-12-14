# Spec: acknowledging an alert for the whole site

Status: implemented (PR #162); acknowledging dismisses an alert from the home page, Behavior 7:
implemented (PR #183); the Alerts page drops an acknowledgement past its `until`: implemented
(PR #308). Builds on [alerts-switch.md](alerts-switch.md) (PR #159) and
decision D10 of [the configurability plan](../plans/configurability.md), which lands with
PR #158.

**Audience:** whoever implements or reviews plan item N14 (step 3 of the configurability plan),
and whoever later adds per-device alert control (N9 to N12) beside it. It says what
acknowledging does to an alert's notifications, what the API takes and refuses, and what users
see.

**Constraints that pull against each other:**

* D10 stops reminders "for everyone" yet says the alert "notifies again when it escalates to
  critical". An escalation below critical is a notification too (alerts-switch.md, Behavior 6).
  Resolved: while acknowledged, an escalation below critical is stored and shown but not
  pushed (Behavior 3).
* D10 says the alert shows who acknowledged it only "when more than one user can see alerts",
  while every change that affects others is audited with its actor. Resolved: the audit row
  always names the actor; only what the API answers to users hides it (Behavior 5).
* Whether more than one user can see alerts depends on the site's users, which today come only
  from `auth.users` in the file (C2) and change with a restart, while plan row S4 and D4 move
  viewers and operators into zbui later. Resolved: the count is taken from wherever the site's
  users come from at the time of the request, which is the file until S4 lands.
* An acknowledgement silences everyone, which makes it a lever any operator holds over every
  user's phone. D10 asks only that reminders stop and that the alert says who and when.
  Resolved: the alert stays on the Alerts page, which says who acknowledged it and when; it
  leaves the home page's banner, the device cards, the navigation badge and the tab title,
  because acknowledging means dismissing it there (owner, 2026-12-06, superseding the first
  version of this spec, where those counted acknowledged alerts as before). Its reminders, and
  the pushes of escalations below critical, stop (Threat model).

## Problem

An active alert re-notifies everyone at its `repeat` until its condition clears
(`AlertEngine.tick` in `app/src/zbui/alerts.py`). Someone who is already handling it, such as
a heater someone has gone to fix, cannot stop the reminders, and nobody else can see that it is
being handled. Muting (`muted_rules`, `muted_locations`) is per user and stops only that user's
pushes.

## Behavior

1. **Acknowledging.** `POST /api/v1/alerts/ack` with `{"rule_id", "device_id", "for"}`
   (operator role) acknowledges the firing alert of that rule and device, for the whole site.
   `for` is required: a duration as rule durations take it (`Span` in
   `app/src/zbui/alert_config.py`, such as `1h`), from 1 minute to 365 days, or null for "until
   it clears". The server stores who acknowledged it, when, and `until` (now plus `for`, or
   null). It answers 200 with the alert as `GET /alerts` lists it.
   * Only a firing alert can be acknowledged, built-in or rule, at any level; a pending one,
     or no alert, answers 404.
   * Acknowledging an acknowledged alert replaces all three values: who, when and until, which
     may be earlier than before.
   * Whether the alert fires is decided as `GET /alerts` lists it (`AlertEngine.active`), and
     the acknowledgement is written as Behavior 6 says, in one transaction with its audit row
     (`alert.ack`, the target `<rule id>|<device id>`, the detail `{"for": "<duration>"}` in
     `fmt_duration`'s form, or `{"for": null}`). An alert that resolves while the request is in
     flight either resolves first, and the request answers 404, or resolves after, and its own
     save clears the acknowledgement; the response then shows the alert as it was acknowledged.
   * It sends the `alert-ack` event, `{"rule_id", "device_id"}`, so open pages refetch
     `/alerts`.
2. **Withdrawing it.** `POST /api/v1/alerts/unack` with `{"rule_id", "device_id"}` (operator)
   clears the acknowledgement the same way, with its audit row (`alert.unack`), sends
   `alert-ack`, and answers 204. An alert that is not acknowledged (Behavior 6) answers 404.
   Reminders resume on their usual clock: the next tick sends one if `repeat` has passed since
   `last_notified_at`.
3. **While acknowledged:**
   * No reminders, for anyone.
   * An escalation to critical ends the acknowledgement and notifies as any escalation does.
   * An escalation to a level below critical is stored and shown on the Alerts page, and not
     pushed; it leaves `last_notified_at`, the reminder clock, as it was.
   * Easing is unchanged (never pushed).
   * Resolving, and anything else that ends the alert (alerts-switch.md, Behavior 7), ends the
     acknowledgement; resolving notifies as it does today. A later breach is a new alert, not
     acknowledged.
   * A change to a built-in alert's severity is not an escalation: the acknowledgement stays.
   * An alert acknowledged at critical stays quiet unless it eases and then escalates to
     critical again, which ends the acknowledgement.

   Each event carries `acknowledged`: whether its alert was acknowledged just before the event.
   The engine emits no reminder for an acknowledged alert, and the notifier skips an `escalated`
   event below critical that carries `acknowledged`.
4. **When the time runs out.** An acknowledgement whose `until` has passed no longer counts
   (Behavior 6): `GET /alerts` answers it as not acknowledged, withdrawing it answers 404, and
   a new acknowledgement replaces it. At the next tick (every 30 seconds), if the alert still
   fires and was not acknowledged again, the engine clears it and, unless a notification went
   out after `until` (an escalation in the gap), emits a `reminder` ("Still active:
   `<name>`"), whether or not the alert has a `repeat`. It is pushed through each
   user's usual filters (minimum severity, mutes, the hourly cap), and restarts the reminder
   clock.
5. **What users see.** `GET /api/v1/alerts` answers `acknowledged` on each alert: null when it
   is pending, not acknowledged or expired, or `{"at", "until", "by"}`, where `until` is null
   for "until it clears" and `by` is the acknowledger's email when the site has more than one
   user, and null otherwise.
6. **Storage.** Three nullable `alert_state` columns, `acked_by`, `acked_at` and `acked_until`
   (migration `0011`), written and cleared together. An alert is acknowledged when its row is
   firing, `acked_at` is set, and `acked_until` is null or later than now; every reader uses
   this one test. Every transition out of firing, and every new firing, clears them. A row from
   before the migration reads as not acknowledged. The acknowledgement survives a restart, and
   re-evaluation (`AlertEngine.rescope`) keeps it while the alert keeps firing.

   The engine's state in memory is the source of truth, as it is for every other column of
   `alert_state`: the acknowledgement is three more fields of `AlertState`, and every save
   writes the whole row.
   * One save lock, separate from `AlertEngine.lock`, serializes the engine's writes of
     `alert_state`: every save goes through one engine method, `AlertEngine.save_state`, which
     takes it, and so does deleting a rule's rows. The lock serves its waiters in turn, so saves
     commit in the order they were started and the stored rows end as memory is.
   * Both routes check the alert and change its three fields in memory with no wait between,
     then save it through `save_state` with their audit row in the same transaction. Anything
     that changes the alert meanwhile changes memory and saves after it, so the stored row ends
     as memory is. The acknowledge route answers from the alert as it stood right after the
     change, before the save.
7. **The UI.**
   * On the Alerts page, each firing alert that is not acknowledged has, for an operator or
     admin, an **Acknowledge** button beside a select labelled "For": until it clears (the
     default), 1 hour, 4 hours, 1 day.
   * An acknowledged alert shows "Acknowledged `<date and time>`", then " by `<email>`" when
     the API answers `by`, then ", until `<date and time>`" when it has an end, in the site's
     timezone and the user's clock, as the history's times are. An operator or admin sees
     **Withdraw acknowledgement** on it. Once its `until` passes on the page's clock (`app.now`),
     the alert shows as not acknowledged, with **Acknowledge** in place of Withdraw, before
     `/alerts` is fetched again, as the home page counts it again (#185).
   * A refused request shows the API's reason next to the alert and reads the alerts again;
     changes show only once the server has confirmed them. A change that succeeds is announced
     in a status region, and focus moves to the control that replaced the one used: Withdraw
     after acknowledging, Acknowledge after withdrawing.
   * The page's event stream refetches `/alerts` on `alert-ack`, as it does on `alert`, so
     every open page shows another user's acknowledgement (`web/src/lib/state.svelte.ts`).
   * An acknowledged alert is dismissed everywhere but the Alerts page: the home page's banner, the
     device cards, the navigation badge and the count in the tab title leave it out, and show none
     of them when every firing alert is acknowledged. It comes back in each when its acknowledgement
     ends while it still fires: withdrawn (Behavior 2) or ended by escalation (Behavior 3), on the
     event each sends, or past its `until` (Behavior 4), which the page checks against its own clock
     (`app.now`) as well as on the reminder that follows. The Alerts page lists it as before, with
     its acknowledged line while the acknowledgement is in force.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the two new routes.
An acknowledgement silences reminders for every user and takes the alert off every user's home
page, so it is a change that affects others.
Any operator can do it, for up to 365 days or until the alert clears, and it stops reminders
and the pushes of escalations below critical. What limits that: the audit row; the alert stays
on the Alerts page, which says when, and by whom on a site with more than one user; an
escalation to critical ends an acknowledgement made below critical, which puts the alert back
on the home page (one acknowledged at critical stays off it until it eases and escalates again
or its time runs out); and any operator can withdraw it.

**Refused**, checked in this order:

1. Either route without the CSRF header: 403, checked before the role
   (`SecurityMiddleware` in `app/src/zbui/api/security.py`).
2. A viewer calling either route: 403, nothing written.
3. A body with an unknown key, a missing or non-string `rule_id` or `device_id`, a missing
   `for` on `ack`, or a `for` that is not null or a duration from 1 minute to 365 days: 422,
   nothing written.
4. Acknowledging an alert that is not firing, or withdrawing one that is not acknowledged: 404.

## Acceptance criteria

Criteria 1 to 7 are tests that fail before the change.

1. An operator acknowledges a firing alert until it clears: no reminder at any later tick, an
   `alert.ack` audit row naming them, and `GET /alerts` shows the acknowledgement with `by` on
   a two-user site and with `by` null on a one-user site. A second acknowledgement by another
   user replaces who, when and until.
2. Acknowledged for 1 hour on a rule with no `repeat`: no reminder before the hour; past it,
   `GET /alerts` answers it as not acknowledged, and the next tick emits one `reminder` that is
   pushed.
3. While acknowledged: an escalation to warning is stored and not pushed; an escalation to
   critical is pushed and ends the acknowledgement; neither escalation moves `last_notified_at`
   except the one to critical; resolving ends it, and the next breach fires unacknowledged; a
   built-in's severity change keeps it.
4. Withdrawing: audited, answers 204, and the next tick sends a reminder when `repeat` has
   passed since `last_notified_at`; withdrawing an unacknowledged or expired acknowledgement
   answers 404, and so does a second withdrawal.
5. An acknowledgement survives a restart and a rule edit that keeps the alert firing, and ends
   with an edit that ends the alert and with deleting the rule. A pending alert answers
   `acknowledged: null`.
6. Each refusal of the Threat model, with a test that fails when its check is removed, and the
   order 403 before 422 before 404. Two saves of one alert started in one order and committed in
   the other leave the stored row as memory is; a save queued before `rescope` removes its alert
   writes no row; an alert that resolves, or escalates to critical, while an acknowledgement is
   being saved ends unacknowledged in memory and in the database.
7. The UI: the Acknowledge button and labelled select for an operator and none for a viewer;
   the acknowledged line with and without `by` and `until`, and gone, with Acknowledge back, once
   `until` passes `app.now` with no new fetch; Withdraw; a refused request's
   reason and its refetch; the announcement and focus after each change; a refetch of `/alerts`
   on the `alert-ack` event. Component tests.
8. `docs/api/openapi.json` regenerated, including the `alert-ack` event in the `/events`
   description; the migration's tests pass on SQLite and TimescaleDB, and a firing row from
   before it reads as not acknowledged; the running app shows an alert acknowledged and
   withdrawn; CHANGELOG, README and `docs/architecture.md` (section 6) describe acknowledging.
9. Dismissing (Behavior 7, owner 2026-12-06): with one alert acknowledged and one not, the banner,
   the device cards, the navigation badge and the tab title count only the other; with every firing
   alert acknowledged, the banner, the cards' alert badges and the navigation badge are gone and the
   title carries no count; once the acknowledgement is withdrawn or ends, each counts it again,
   including once `until` is past `app.now` with no new fetch. Unit and component tests fail before
   the change (`web/src/lib/alerts.test.ts`, `DeviceCard.test.ts`, and `web/src/App.test.ts` for the
   banner, badge and title). In the running app, an acknowledged alert leaves the home page's banner
   while the Alerts page still lists it, and the Alerts page, reached without a reload after the
   alert's rule is deleted, no longer lists it as firing (`test_manage_alerts_last` in
   `tests/e2e/test_e2e.py`). CHANGELOG, README and `docs/architecture.md` (section 6) say that
   acknowledging takes the alert off the home page.

## Out of scope

* A per-user snooze, rejected by D10.
* Acknowledging from a push notification's action button, or closing notifications already on
  users' devices when an alert is acknowledged.
* Per-device alert control (N9 to N12): the next spec.
* Acknowledging a pending alert.

## Deferred

None yet.

## Assumptions

* "The home panel" (owner, 2026-12-06) is taken to be everything outside the Alerts page that
  counts firing alerts: the banner, the device cards on the home and location pages, the
  navigation badge and the tab title. Dismissing in some of them and not others would leave the
  badge counting alerts the banner no longer shows.
* Acknowledging needs the operator role, as device control does: viewers read, and an
  acknowledgement silences everyone.
* The acknowledgement lives on the alert's state row rather than in a table of its own: there
  is at most one per alert, and it ends with the alert.
* No new kinds of alert event (`AlertEventOut.kind`): the audit log records who acknowledged and
  withdrew, and the history shows the `reminder` that ends a timed acknowledgement. The end of
  an acknowledgement by escalation or resolving is visible as that event.
* "Can see alerts" counts the site's users, today those in `auth.users`: every user has at
  least the viewer role, and every role sees the Alerts page.
* The withdrawal is a `POST` to its own path rather than a `DELETE` with a body, which some
  proxies drop.
* A save that fails leaves memory changed and unsaved, as any alert-state save does today: the
  request answers 500, the change has no audit row, and it is saved by the alert's next save or
  lost at a restart. Undoing it would need its own handling of a failing database, which no
  other alert state has.
* `alert.unack` audit rows carry no detail: the target names the alert.
* The durations offered are 1 hour, 4 hours and 1 day; the API takes any duration in its limits.
