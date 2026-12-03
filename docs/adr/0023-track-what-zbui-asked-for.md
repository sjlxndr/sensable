---
status: accepted
date: 2026-12-03
---

# zbui tracks what it asked a device for, until it is done

Takes up [ADR-0010](0010-device-control-feature-flag.md)'s "state verification after
commands", which was never built, and in its phase 2 replaces the 25 s wait in
[docs/specs/z2m-maintenance.md](../specs/z2m-maintenance.md) (ADR-0022 phase 3).

## Audience

The owner, who settled the decisions below, and whoever writes each phase's spec, who
takes the requirement, the phase order and the conflicts from here.

## Context and Problem Statement

The requirement as stated by the owner (2026-12-03): zbui should manage state and show whether
it is in sync. It keeps the intended state on the server, sends it to the device, and sends it
again later if that times out and the state is not applied. The owner chose one decision record
covering both device commands and the maintenance functions, with commands built first.

What zbui does today:

* **Commands.** The `command` route in `app/src/zbui/api/routes.py` publishes
  `<base>/<name>/set` through `Ingest.publish_set` and answers 202 with `status: "sent"`.
  Nothing records it. The device page then shows "Command sent; waiting for the device to
  confirm.", and nothing ever confirms: a later report arrives through `Ingest._state` and the
  `state` event, but nothing ties it to the command.
* **Re-interview and reconfigure.** Each route holds the browser's request open until
  Zigbee2MQTT answers, at most 25 s, because Pomerium ends a request at 30 s. A slower answer is
  lost: zbui says Zigbee2MQTT may still be working, and never learns the outcome.

What Zigbee2MQTT 2.14.3 gives back, read from its source and zigbee-herdsman 11.2.0's:

* **A set has no acknowledgement.** No response topic, no transaction id
  (`onMQTTMessage` in `lib/extension/publish.ts`). When the device accepts the command (a ZCL
  default response, within 10 s), Zigbee2MQTT publishes the value it sent as the device's state
  on `<base>/<name>`. That is an assumed value, not a reading, and it is published only while
  the device's `optimistic` setting is on, which is the default. The device's own reports arrive
  later on the same topic.
* **A failed set publishes no state.** It logs `Publish 'set' '<key>' to '<name>' failed: ...`,
  which reaches `<base>/bridge/logging` as a log line.
* **`<name>/get`** asks the device to read an attribute; the answer arrives as an ordinary state
  report.
* **Sleeping devices.** zigbee-herdsman queues a command that fails to send, and sends it when
  the device next talks, but only for a device whose check-in interval it knows
  (`Device.resetPendingRequestTimeout`, `RequestQueue`); for any other, the send fails.
* **Interview and configure** answer on `bridge/response/...` with the request's
  `transaction`. An interview also leaves `interview_state` in `bridge/devices`. A configure
  leaves no lasting mark zbui can read: its marker (`meta.configured`) stays in Zigbee2MQTT's
  own database. A success logs `Successfully configured ...` to `bridge/logging` and
  republishes `bridge/devices`, which differs only if the device's reporting changed.

## Phases

Each phase gets its own spec, branch and PR, in this order:

1. **Commands.** zbui records each command as an intent, shows it as pending to every client,
   marks it applied when the device's state matches, and sends it again when it is not applied
   in time.
2. **Maintenance in the background.** A re-interview or reconfigure answers at once; zbui keeps
   the request and tells every client its outcome when Zigbee2MQTT answers, however long that
   takes. Nothing is sent twice (Decided, below).

The two share how a pending item is stored, how a client learns of it on page load and over
the `events` stream, and how the page shows it.

## Where these conflict

* **Sending again against the maintenance functions.** The requirement says to send again.
  A second reconfigure while one runs answers ok and does nothing; a second re-interview while
  one runs fails. Settled for phase 2: no resend (Decided).
* **"However long that takes" against an answer that never comes.** Zigbee2MQTT answers a
  request only once, and a restart of Zigbee2MQTT mid-request loses the answer, so a tracked
  re-interview or reconfigure would stay pending for good. Phase 2's spec sets a limit well past
  any real interview, after which zbui reports the outcome as unknown.
* **Intended state against a person at the device.** If zbui holds the intended state for good,
  it would turn a plug back on after someone switched it off at the plug. If it holds it only
  until it is applied once, it never fights a person, but it does not keep the device in that
  state either. Settled: an intent ends once applied (Decided).
* **"Applied" against Zigbee2MQTT's assumed state.** With `optimistic` on, the state Zigbee2MQTT
  publishes means the device accepted the command, not that it reported the new value. With
  `optimistic` off, nothing may be published until the device reports, which a sleeping device
  may not do for an hour. A rule that waits for a match needs a limit, or it resends for ever.
  Settled: a short limit, after which the intent is shown as not confirmed (Decided).
* **Sending again against zigbee-herdsman's own queue.** For a sleeping device whose check-in
  interval herdsman knows, herdsman decides per command whether to queue it
  (`Request.defaultSendPolicy`, read from source, not tested): an on/off `on` is sent at once
  and fails while the device sleeps; an `off` that fails to send is queued, and a repeat merges
  into it; a `toggle` is queued the same way, but repeats stack, so every resend would flip the
  device once more when it wakes. A queued command expires after a timeout herdsman derives from
  the check-in interval. The device page sends only absolute values (`toggle` in
  `web/src/routes/Device.svelte` sends `value_on` or `value_off`), but the API also accepts
  `TOGGLE` for a binary property (`_validate_command` in `app/src/zbui/api/routes.py`).
  Settled: a relative value is never sent again (Assumptions).
* **Keeping intent across a restart against acting late.** An intent kept in the database
  survives a restart, but sending a stale one hours later could switch a heater on when nobody
  expects it. Settled: intents are held in memory only (Decided).
* **Two people at once.** Two operators may ask for different values. Settled: one intent per
  device and property, the newer replacing the older (Assumptions).
* **ADR-0010's flag.** Commands stay behind `features.control` and the operator role; tracking
  them changes neither.

## Decided

* One decision record for commands and the maintenance functions, commands built first (owner,
  2026-12-03).
* Phase 2 sends nothing twice: a re-interview or reconfigure is tracked until Zigbee2MQTT
  answers, and only reported.
* An intent ends once the device's state matches it. zbui makes sure a command got through; it
  does not hold the device in that state afterwards, so a person who changes it at the device
  is never overridden (owner, 2026-12-03).
* zbui sends a command again when the device's state does not match it 15 s after the last
  send, three sends in all, about 45 s. After the third, the intent ends as not confirmed, every
  client is told, and nothing more is sent. Zigbee2MQTT waits up to 10 s for a device to accept
  a command, so 15 s is past its own answer. The spec makes both numbers settings (owner,
  2026-12-03).
* Intents are held in memory only: a restart of zbui drops any still pending, so zbui never
  sends a command long after it was asked for (owner, 2026-12-03).

## Assumptions

Decided while writing this record, below the bar for the owner's decision:

* A relative value (`TOGGLE`) is sent once and never again: with no target value there is no
  match to wait for, and a resend could flip the device twice. It is shown as sent, not as
  pending.
* One intent per device and property; a new command replaces any intent still pending for it.
* Phase 2's spec sets the limit on a request Zigbee2MQTT never answers.

## Open decisions

None.
