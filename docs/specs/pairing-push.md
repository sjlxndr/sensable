<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: a push to admins when pairing opens

Status: draft

Settles the item [ADR-0015](../adr/0015-pairing-from-the-zbui-ui.md) deferred: a push
notification to admins when permit join opens (#58). Amends
[transports.md](transports.md): the transport contract gains a `PairingOpened` event.

## Audience

The owner, who decided who receives the push; whoever builds it, who takes the behavior and the
criteria from here; and whoever adds a transport that can open a join window, who learns from
"The event" what to emit.

## Problem

While Zigbee2MQTT's permit join is open, any Zigbee device in radio range can join the network.
It can be opened from Sensable's Devices page, from the Zigbee2MQTT frontend or with
`./sensable pair`, and nothing tells an admin when it opens. A push makes an opening that an
admin did not start visible.

## Behavior

### The event

1. The transport contract gains `PairingOpened(opener: str | None)`: the transport's join window
   went from not open to open. `opener` is the email of the Sensable user whose request opened
   it, or None when something else did or the transport cannot tell. The core refuses it for no
   device, as it does `Health`, and hands it to the notifier with the transport's `title`.
2. Zigbee2MQTT emits it when a `bridge/info` message has `permit_join: true` and the previous
   `bridge/info` it parsed did not (false, missing, or no previous message on this connection).
   A `permit_join: true` after a `true` (an extended window) emits nothing.
3. Before Zigbee2MQTT sends a `permit_join` request with a `time` above zero for a Sensable user,
   it records that user's email and the time. The next opening it sees within
   `request_timeout` plus 5 seconds of that record carries the email as `opener`; a failed or
   unanswered request clears the record, and an opening uses it at most once. The record is
   made before the request, because Zigbee2MQTT may publish `bridge/info` before its answer.

### The push

4. On `PairingOpened`, every admin receives one push except the admin whose email is `opener`
   (compared without case). An admin is a user in force with the admin role, as
   `docs/specs/users-in-zbui.md` decides; a user removed from the allowlist is never notified.
5. It follows the user's push switch (`push.enabled`) and the per-user hourly cap that alert
   pushes share, and needs a subscribed browser. It ignores the alert filters (`min_severity`,
   `resolved`, `muted_rules`, `muted_locations`): it is not an alert.
6. It is sent whether or not `features.pairing` is on: with pairing off, Sensable cannot open
   the window, so any opening came from another tool.
7. The message: title `Pairing opened`; body `<transport title> is letting new devices join. If
   you did not open it, close it from the Devices page.`; tag `pairing|<transport kind>`, so a
   later opening replaces the earlier notification; url `/devices`; urgency normal; not kept on
   screen. With push not configured (no VAPID key), nothing is sent.

## Scope

### In scope

1. **The event.** Zigbee2MQTT's tests: a `bridge/info` going from false to true emits one
   `PairingOpened(None)`; true then true emits nothing; the first `bridge/info` on a connection
   with `permit_join: true` emits one; an opening after a Sensable admin's `POST
   /transports/zigbee2mqtt/permit-join` carries that admin's email, also when `bridge/info`
   arrives before the request's answer; an opening after the record has expired, or after a
   failed request, carries None; a second opening does not reuse the record.
2. **The push.** Core tests with the throwaway transports: on `PairingOpened`, each subscribed
   admin with push on gets one message with the fields in Behavior 7, except the opener (in any
   case); an operator, a viewer, an admin with push off, an admin removed from the allowlist
   and an admin with no subscription get none; an admin past the hourly cap gets none; the
   alert filters do not stop it; `features.pairing` off does not stop it.
3. **Contract text.** transports.md's event table lists `PairingOpened`, and its "Amended by"
   line points here.

### Out of scope

- A push when pairing closes, or when an opening is extended.
- A setting to turn this push off on its own; the push switch covers it.
- Showing the window's end time in the push.
- Audit entries for the push; the opening itself is already audited when Sensable opens it.

### Deferred

None.

### Assumptions

- Recipients are every admin except the opener (owner, 2026-12-18): an admin who opens pairing
  in Sensable knows; any other opening is the one worth a push.
- It follows only the push switch and the cap, not the alert filters, and is not gated on
  `features.pairing` (decided under the threshold, from #58's open questions).
- A restart or cutover while the window is open notifies again: the new connection has no
  previous `bridge/info`. Rare, and better than missing an opening.
- Only the active color runs connections, so one push per opening (blue-green-standup.md: a
  parked color opens no connection).
- The opener's email never leaves the server; the push names the transport only.

## Threat model

No new boundary. The trigger is `permit_join` from Zigbee2MQTT's `bridge/info`, which
`Bridge._bridge` already parses and keeps only when it is a boolean. The push goes to the push
services that alert pushes already use, through `Notifier.send` and its checks. Its text is
fixed apart from the transport's `title`, which is a constant in the transport's code.
