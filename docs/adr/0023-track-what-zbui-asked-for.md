---
status: accepted
date: 2026-12-03
---

# zbui tracks what it asked a device for, until it is done

Amended by [ADR-0031](0031-firmware-updates-as-a-transport-capability.md): a firmware
update is tracked in the background from the status its transport reports, and never resent.

Amended by [ADR-0029](0029-radios-as-transport-plug-ins.md): a command to a device that takes
writes late is stored and tracked like a settings change, and sent once.

Amended by [ADR-0026](0026-remote-settings-behind-a-transport-interface.md) for settings
stored on a device: a change to one is stored, outlives a restart, and is tracked for up to a
day, where a command intent is held in memory.

Takes up [ADR-0010](0010-device-control-feature-flag.md)'s "state verification after
commands", which was never built. Its phase 2 amends
[docs/specs/z2m-maintenance.md](../specs/z2m-maintenance.md) and
[ADR-0022](0022-device-administration-from-the-zbui-ui.md) phase 3, whose requests wait at most
25 s for Zigbee2MQTT's answer.

## Audience

The owner, who settled the decisions below, and whoever writes each phase's spec, who takes
the requirement, the phase order, the conflicts and the list under "Left to the phase specs"
from here.

## Context and Problem Statement

The requirement as stated by the owner (2026-12-03): zbui should manage state and show whether
it is in sync. It keeps the intended state on the server, sends it to the device, and sends it
again later if that times out and the state is not applied. The owner chose one decision record
covering both device commands and the maintenance functions, with commands built first.

What zbui does today:

* **Commands.** The `command` route in `app/src/zbui/api/routes.py` publishes
  `<base>/<name>/set` through `Ingest.publish_set` and answers 202 with `status: "sent"`.
  Nothing records it beyond the audit log. The device page then shows "Command sent; waiting
  for the device to confirm.", and nothing ever confirms: a later report arrives through
  `Ingest._state` and the `state` event, but nothing ties it to the command.
* **Re-interview and reconfigure.** Each route holds the browser's request open until
  Zigbee2MQTT answers, at most 25 s, because Pomerium ends a request at 30 s. A slower answer is
  lost: zbui says Zigbee2MQTT may still be working, and never learns the outcome.

What Zigbee2MQTT 2.14.3 gives back, read from its source and zigbee-herdsman 11.2.0's:

* **A set has no acknowledgement.** No response topic, no transaction id
  (`onMQTTMessage` in `lib/extension/publish.ts`). When the device accepts the command (a ZCL
  default response; herdsman waits up to 10 s for each command it sends), Zigbee2MQTT publishes
  the converter's idea of the new state on `<base>/<name>`. That is an assumed value, not a
  reading, and it is published only while the device's `optimistic` setting is on, which is the
  default. It need not equal what was sent: a converter may publish under another key or a
  rounded value, or nothing at all. The device's own reports arrive later on the same topic.
* **A failed set publishes no state.** It logs `Publish 'set' '<key>' to '<name>' failed: ...`,
  which reaches `<base>/bridge/logging` as a log line.
* **Sleeping devices.** zigbee-herdsman queues a command that fails to send, and sends it when
  the device next talks, but only for a device it treats as sleepy: one whose check-in interval
  it knows, or one with the Poll Control cluster (`Device.resetPendingRequestTimeout`,
  `Device.fromDatabaseRecord`, `RequestQueue`). For any other, the send fails.
* **Interview and configure** answer on `bridge/response/...` with the request's
  `transaction`. An interview also leaves `interview_state` in `bridge/devices`. A configure
  leaves no lasting mark zbui can read: its marker (`meta.configured`) stays in Zigbee2MQTT's
  own database. A success logs `Successfully configured ...` to `bridge/logging` and
  republishes `bridge/devices`, which differs only if the device's reporting changed.

## Phases

Each phase gets its own spec, branch and PR, in this order:

1. **Commands.** zbui records each command that sets an absolute value as an intent, shows it
   as pending, marks it applied when a state message for the device matches it, and sends it
   again when it is not applied in time.
2. **Maintenance in the background.** A re-interview or reconfigure answers at once; zbui keeps
   the request and tells clients its outcome when Zigbee2MQTT answers, or when a limit passes.
   Nothing is sent twice (Decided, below). The phase 2 spec amends z2m-maintenance.md's 204,
   502 and 504 answers and its audit results, and adds an "Amended by" line to ADR-0022.

The two share how a pending item is kept and how a client learns of it on page load and over the
`events` stream. They differ in where a pending item is shown: a pending command on the device
page, a pending re-interview or reconfigure only in the Administration page's Set up devices
panel (Decided).

## Out of scope

* Device functions this record does not track: OTA, bindings, groups (including a group's
  `set` topic, which zbui does not send).
* ADR-0010's `features.control` flag and the roles that may send commands, re-interview or
  reconfigure: tracking changes neither.
* Holding a device in a state after it is applied (Decided).

## Where these conflict

* **Sending again against the maintenance functions.** The requirement says to send again.
  A second reconfigure while one runs answers ok and does nothing; a second re-interview while
  one runs fails. Settled for phase 2: no resend, and a second request for a device while one
  is still pending is refused (Decided, Assumptions).
* **Waiting for an answer against an answer that never comes.** Zigbee2MQTT answers a request
  only once, and a restart of Zigbee2MQTT mid-request loses the answer. Settled: a tracked
  request ends as unknown after a limit (Assumptions).
* **Intended state against a person at the device.** If zbui holds the intended state for good,
  it would turn a plug back on after someone switched it off at the plug. Settled: an intent
  ends once applied (Decided). Until then, a resend can still undo a change made at the device
  in the few seconds before the match.
* **"Applied" against Zigbee2MQTT's assumed state.** With `optimistic` on, the state Zigbee2MQTT
  publishes means the device accepted the command, not that it reported the new value, and a
  device report that contradicts it later is not checked against the ended intent. With
  `optimistic` off, nothing may be published until the device reports, which a sleeping device
  may not do for an hour, and a rounded report may never equal the value sent. Settled: a short
  limit, after which the intent is shown as not confirmed (Decided); the page words a match as
  "applied", not "confirmed by the device" (Assumptions).
* **Sending again against zigbee-herdsman's own queue.** For a sleeping device, herdsman decides
  per command whether to queue it (`Request.defaultSendPolicy`, read from source, not tested):
  an on/off `on` is sent at once and fails while the device sleeps; an `off` that fails to send
  is queued, and a repeat merges into it; a `toggle` is queued the same way, but repeats stack,
  so every resend would flip the device once more when it wakes. A queued command expires after
  a timeout herdsman derives from the check-in interval (a day when that is unknown, and it can
  be longer), so a queued `off` can still arrive after zbui has shown the intent as not
  confirmed. zbui cannot withdraw it. The device
  page sends only absolute values (`toggle` in `web/src/routes/Device.svelte` sends `value_on`
  or `value_off`), but the API also accepts `TOGGLE` for a binary property
  (`_validate_command` in `app/src/zbui/api/routes.py`). Settled: a relative value is never
  sent again (Assumptions).
* **Keeping intent across a restart against acting late.** An intent kept in the database
  survives a restart, but sending a stale one hours later could switch a heater on when nobody
  expects it. Settled: intents are held in memory only (Decided), and so are phase 2's requests
  (Assumptions).
* **Telling every client against what each may see.** The `events` stream reaches every
  signed-in user, viewers included, and the bus drops an event for a client that falls behind.
  A Zigbee2MQTT error text names the device and the Zigbee stack's message, which today only the
  admin who asked sees. Settled: what the stream carries, and how a client that missed the end
  recovers (Assumptions).
* **Two people at once.** Two operators may ask for different values. Settled: one intent per
  device and property, the newer replacing the older (Assumptions).

## Decided

* One decision record for commands and the maintenance functions, commands built first (owner,
  2026-12-03).
* Phase 2 sends nothing twice: a re-interview or reconfigure is tracked until Zigbee2MQTT
  answers, and only reported.
* Phase 2 shows a pending re-interview or reconfigure only in the Set up devices panel on the
  Administration page, on that device's row. The device page shows one only once it has
  ended, with its outcome (owner, 2026-12-03).
* An intent ends once a state message matches it. zbui makes sure a command got through; it
  does not hold the device in that state afterwards, so once applied, a person who changes it at
  the device is never overridden (owner, 2026-12-03).
* zbui sends a command again when no state message has matched it 15 s after the last send,
  three sends in all, about 45 s. After the third, the intent ends as not confirmed and nothing
  more is sent (owner, 2026-12-03). 15 s is past herdsman's 10 s wait for a single command. The
  spec makes both numbers settings.
* Intents are held in memory only: a restart of zbui drops any still pending, so zbui never
  sends a command long after it was asked for (owner, 2026-12-03).

## Assumptions

Decided while writing this record, below the bar for the owner's decision:

* **What matches.** Only a state message for the device that arrives after the send counts,
  never the state zbui already held, so a stale stored value cannot end an intent. It is checked
  on every such message, including one `Ingest._state` skips as a republish. Values compare
  through the property's `to_value` (`app/src/zbui/catalog.py`) where it gives a number, so a
  binary `ON` and a number sent as `1.0` match what Zigbee2MQTT publishes for them, and as
  equal JSON values otherwise.
* **Relative values.** A `TOGGLE` is sent once and never again: with no target value there is no
  match to wait for, and a resend could flip the device twice. It is shown as sent, not as
  pending, and it ends any intent still pending for that property, as any new command does.
* **One intent per device and property.** A new command replaces any intent still pending for
  it.
* **Each resend is checked again** for what can change while zbui runs: the device still known
  to zbui and not hidden, MQTT connected. A resend that fails one ends the intent as not
  confirmed. `features.control` is not checked again: the site config changes only with a
  restart, which drops every intent. Resends are audited as one `device.command` entry, not
  one each.
* **What the stream carries.** Each pending item, applied, not confirmed or finished event
  carries the device, the property or action, the value and the outcome, and goes to every
  signed-in user, as the `state` event does today. It carries no requester identity and no
  Zigbee2MQTT error text; the error text of a re-interview or reconfigure is read from an
  admin-only endpoint.
* **Recovering a missed end.** Every pending item carries its deadline. A client reads tracked
  items on page load and on reconnect, and stops showing an item as pending once its deadline
  passes, reading again then. An item stays in that read, with its outcome, for a few minutes
  after it ends, so a client that missed the end still learns it; the spec sets how long. The
  error text is in that read for admins only. After a restart of zbui every item is gone from
  that read.
* **Phase 2's requests are held in memory only**, as intents are: a restart of zbui loses their
  outcome, which is the same loss as a restart of Zigbee2MQTT mid-request.
* **Wording.** The page calls a matched intent "applied", not "confirmed by the device": with
  `optimistic` on, the match may be Zigbee2MQTT's assumed state.
* **Phase 2 refuses a second request** for a device while one is still pending (an ended one
  kept in the read does not count), reversing z2m-maintenance.md's "out of scope" for it:
  otherwise a second reconfigure would report Zigbee2MQTT's empty `ok` as success.
* **Every pending re-interview or reconfigure is in the Set up devices panel.** The panel lists
  devices that still need setting up, and the one whose panel is open (`rows` in
  `web/src/components/SetupDevices.svelte`). Phase 2 adds a device to it while the device has a
  pending request, including one started from the device page, and its spec keeps the device
  there until the ended request is dropped, so the outcome shows where the pending line was
  ([maintenance-tracking.md](../specs/maintenance-tracking.md)).
* **Phase 2's limit** for an unanswered request is minutes, not seconds: nothing has yet timed a
  real interview past zbui's 25 s, so the spec sets it generously. The request then ends as
  unknown.
* **The site runs** the Zigbee2MQTT version `compose.yaml` pins, with `optimistic` at its
  default. A device with `optimistic: false` still works, but needs its own report to match.

## Left to the phase specs

* Phase 1: a command to a device reported offline; a device renamed mid-pending (resends use
  the current friendly name); how the page shows pending, applied and not confirmed.
* Phase 2: how the Set up devices panel shows a pending request, and how it and the device page
  show an ended one.

## Open decisions

None.
