# Spec: track device commands until applied

Status: draft. Phase 1 of [ADR-0023](../adr/0023-track-what-zbui-asked-for.md), which settled
the behavior's shape: an intent per command, resent when no state matches it, three sends 15 s
apart, ended once applied, held in memory only (owner, 2026-12-03), and the assumptions listed
there. This spec fills in what ADR-0023 left to it.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and the
gate reviewer. Operators land here to learn what "pending", "applied" and "not confirmed" mean on
a device page.

## Constraints and where they conflict

* **A match may be Zigbee2MQTT's own assumption.** With `optimistic` on (the default),
  Zigbee2MQTT publishes the value it sent as soon as the device accepts the command, so
  "applied" means accepted, not reported. With it off, only the device's own report can match,
  and a value the device rounds never matches, so a command that worked ends as not confirmed.
  ADR-0023 accepts both; the page says "applied", never "confirmed by the device".
* **Availability is a hint, not a fact.** A device Zigbee2MQTT reports offline may still take a
  command, and one reported online may not. zbui does not refuse a command to an offline device;
  the device page already disables its controls while the device is offline
  (`web/src/routes/Device.svelte`), and an API client that sends one gets the same tracking as any
  other.
* **The first send is the route's; the rest are zbui's.** The `command` route answers 403, 404,
  422 or 503 for a first send that cannot go out, and the caller sees why. A resend has no caller
  to answer, so a resend that cannot go out ends the intent as not confirmed.
* **Every client sees every intent.** The `events` stream has no per-user filter, and a
  device's `state` events already reach every signed-in user; an intent says no more than the
  state it is waiting for, and carries no requester (ADR-0023).

## Terms

* **Intent**: what zbui asked one property of one device to become, from the first send until it
  ends. At most one is pending per device and property.
* **Pending**: sent, no state message has matched it yet, and it has sends or time left.
* **Applied**: a state message for the device, processed after the intent was recorded, carried
  the property with a matching value.
* **Not confirmed**: the last send's wait passed with no match, or a resend could not go out.
* **Replaced**: a newer command for the same device and property ended it.
* **Matching value**: the property's `to_value` (`PropertySpec.to_value` in
  `app/src/zbui/catalog.py`) gives the same number for both, or, where it gives none for either,
  their JSON encodings are equal.

## Behavior

### Tracking

1. The `command` route records an intent for an absolute value, then publishes the first send.
   Recording first means a state message processed while the publish is awaited can match it.
   The intent records the device id, never its friendly name.
2. A `TOGGLE` is published once and records no intent. It still ends any pending intent for that
   device and property as replaced, as every command does.
3. Every state message `Ingest._state` handles for a device is checked against that device's
   pending intents, including one it then skips as a republish (`is_republish`). The check runs
   before the republish return.
4. When no state has matched it `resend_after` (15 s) after a send, zbui sends it again, up to
   `max_sends` (3) sends in all. `resend_after` after the last send, it ends as not confirmed.
   `resend_after`, `max_sends` and `keep_ended` (below) are attributes of the tracker, set in
   tests, like Ingest's timeouts; none is in the site config.
5. Before each resend, zbui checks what can change while it runs: the device is known to zbui
   and not hidden, and MQTT is connected. A resend that fails either ends the intent as not
   confirmed and is not published. A resend publishes to the device's current
   friendly name, so a rename while pending does not lose it.
6. Resends are not audited; the route's one `device.command` audit entry covers the intent.
7. An ended intent stays readable for `keep_ended` (5 minutes) after it ends, then is dropped.
8. Nothing is stored. A restart of zbui drops every intent; nothing is resent after one. No
   criterion tests this: it is the absence of a table, and the change adds none.

### The API

9. `POST /devices/{id}/commands` answers 202 with `status` `"pending"` and the intent
   (`intent`) for an absolute value, or `status` `"sent"` and `intent: null` for a `TOGGLE`. Its
   refusals (403, 404, 422, 503) are unchanged, and a refused command records no intent.
10. `GET /commands` lists every intent zbui holds, pending and recently ended, for the viewer
    role and above, newest first. Each intent: `id`, `device`, `property`, `value`, `status`
    (`pending`, `applied`, `not_confirmed` or `replaced`), `sends`, `deadline` (when the current
    wait ends, while pending), `ended` (when it ended, or `null`). No requester, no friendly
    name. Intents for a hidden device are left out.
11. Every change to an intent (recorded, resent, ended) publishes a `command` event on the
    `events` stream carrying that intent, in the same shape, except for a hidden device, whose
    intents publish no event.

### The device page

12. Each control on the device page shows the newest intent for its property, if any, in a
    status line beside the control (`role="status"`):
    * pending: "Turning on, waiting for the device (send 2 of 3)." (or "off", or "Setting to
      <value>" for a non-binary property);
    * applied: "Applied.";
    * not confirmed: "Not confirmed: the device did not report the new state. Check that it is
      powered and in range, then try again.";
    * replaced: nothing; the newer intent shows instead.
13. The page reads `GET /commands` on load and on every reconnect, and applies `command` events
    as they arrive. A pending intent whose deadline passes with no event makes the page read
    `GET /commands` again, so a dropped event cannot leave it pending.
14. "Command sent; waiting for the device to confirm." goes; the status line replaces it. A
    failed POST still shows the API's error, as now.

## Scope

### In scope

Acceptance criteria; each is shown by a test that fails without the behavior.

1. An absolute command records a pending intent, and a later state message with a matching
   value ends it as applied (Behavior 1, 3; Terms, Matching value). A binary `ON` matches a
   published `ON`; a numeric `21` matches a published `21.0`.
2. A state message processed before the intent was recorded does not apply it, and the value
   zbui already held does not (Behavior 1, 3).
3. A republished state message (`is_republish` true) with a matching value applies the intent
   (Behavior 3).
4. With no match, zbui resends after `resend_after`, three sends in all, and ends the intent as
   not confirmed `resend_after` after the third (Behavior 4).
5. A resend while the device is hidden or gone, or MQTT is down, ends the intent as not
   confirmed and publishes nothing (Behavior 5).
6. A resend after a rename publishes to the new friendly name (Behavior 5).
7. A new command for the same device and property ends the pending one as replaced; a `TOGGLE`
   does too, and records no intent of its own (Behavior 2; ADR-0023).
8. Ended intents stay in `GET /commands` for `keep_ended`, then are gone (Behavior 7).
9. `POST /commands` answers `pending` with the intent, or `sent` with `intent: null` for a
   `TOGGLE`; its existing refusals record no intent (Behavior 9).
10. `GET /commands` refuses an unauthenticated request, leaves out a hidden device's intents and
    carries no requester (Behavior 10; Threat model).
11. Each recorded, resent and ended intent publishes a `command` event, and a hidden device's
    publish none (Behavior 11).
12. Only one `device.command` audit entry is written per command, however many sends
    (Behavior 6).
13. The device page shows the pending, applied and not confirmed lines for a control, and
    drops the old "Command sent" message (Behavior 12, 14).
14. The page applies `command` events, reads `GET /commands` on load and reconnect, and reads it
    again when a pending intent's deadline passes with no event (Behavior 13).
15. End to end, with control on in the e2e stack: an operator turns the simulator's plug off
    and the page shows "Applied." (Behavior 1, 3, 12).

### Out of scope

* Re-interview and reconfigure in the background (ADR-0023 phase 2).
* Holding a device in a state after it is applied (ADR-0023, Decided).
* Storing intents, or resending after a restart (ADR-0023, Decided).
* Withdrawing a command zigbee-herdsman has queued for a sleeping device (ADR-0023: zbui cannot).
* Operator-facing settings for `resend_after`, `max_sends` or `keep_ended`.
* Group commands; zbui sends none.

### Deferred

None yet.

### Assumptions

* The three numbers are tracker attributes, like Ingest's timeouts, not site config: ADR-0023
  asks for them as settings so they can change cheaply, and a constant in one place does that.
* A resend does not check `features.control`: the site config cannot change while zbui runs
  (nothing reassigns `cfg`), and changing it means a restart, which drops every intent. This
  spec corrects ADR-0023's Assumptions to match.
* A command to a device reported offline is sent and tracked like any other (Constraints).
* `GET /commands` is open to viewers, as device state is; it is not gated on `features.control`,
  and is empty while control is off.
* `keep_ended` is 5 minutes, ADR-0023's "a few minutes".
* An intent's `id` is a random UUID, so the page can tell a replacing intent from the one it
  replaced.

## Threat model

* **What crosses the boundary.** Commands come from signed-in operators through Pomerium; state
  messages come from Zigbee2MQTT and, beneath it, from devices. Intents go out to every signed-in
  user over `GET /commands` and the `events` stream.
* **Who controls it.** Operators control what is asked; devices and Zigbee2MQTT control what is
  reported, and so whether an intent matches.
* **What must be refused.**
  * A command from anyone without the operator role, or while `features.control` is off: the
    route's existing 403s, unchanged, and no intent recorded (criterion 9).
  * A resend once the device is hidden or gone: not published (criterion 5).
  * `GET /commands` without a signed-in user (criterion 10).
  * A hidden device's intents in `GET /commands` and on the `events` stream (criteria 10 and
    11), as `GET /devices` leaves the device out.
* **What a device can do.** A device or a forged state message can end an intent as applied
  when it was not; the cost is a missing resend, which a person sees as the device not
  changing. It cannot make zbui send anything zbui was not asked to send.
* **Scanning.** The repository has no pull request CI (ADR-0019); the local suite runs gitleaks
  and `pip-audit`, and `npm audit` for the web dependencies, so the dependency and secret
  scanning is in place.
