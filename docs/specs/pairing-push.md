<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: a push to admins when pairing opens

Status: implemented (PR #351)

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
`./sensable pair` (which publishes straight to the broker), and nothing tells an admin when it
opens. A push makes an opening visible to every admin who did not start it.

## Behavior

### The event

1. The transport contract gains `PairingOpened(opener: str | None)`: the transport's join window
   went from not open to open. `opener` is the email of the Sensable user whose request opened
   it, or None when something else did or the transport cannot tell. It names no device:
   `Ingest._refusal` passes it as it passes `Health`, and it is never counted as a dropped event.
2. Zigbee2MQTT emits it when a `bridge/info` message has `permit_join: true` and the last
   `bridge/info` the transport parsed since the process started did not (false, missing, not a
   boolean, or no earlier message), after that message's `Health`. A `permit_join: true` after a
   `true` (an extended window, or the retained message again after an MQTT reconnect) emits
   nothing. A restart or a cutover starts with no earlier message, so a window open at that
   moment is reported again.
3. Before Zigbee2MQTT sends a `permit_join` request with a `time` above zero for a Sensable
   user, it records that user's email and the moment it recorded it, replacing any earlier
   record. The next opening it sees within `request_timeout` plus 5 seconds of that record
   carries the email as `opener` and uses the record up. A `permit_join` request that fails or
   goes unanswered, any `permit_join` request with `time` 0, and turning `features.pairing` off
   clear the record. The record is made before the request, because Zigbee2MQTT may publish
   `bridge/info` before its answer.

### The push

4. On `PairingOpened`, every admin receives the push except the admin whose email is `opener`
   (compared without case). An admin is a user in force with the admin role, as
   `docs/specs/users-in-zbui.md` decides; a user removed from the allowlist is never notified.
   The push is sent to each of the admin's subscribed browsers.
5. It follows the user's push switch (`push.enabled`) and needs a subscribed browser. It ignores
   the alert filters (`min_severity`, `resolved`, `muted_rules`, `muted_locations`): it is not an
   alert. It neither counts against nor is stopped by the hourly cap on alert pushes, and does not
   add to the "more alerts suppressed" count. Instead, at most one pairing push goes out per
   transport and opener (None counting as one opener) per 60 seconds, counted from the last one
   that was sent to a subscription; an opening inside that time sends nothing and is logged. An
   opening sent to nobody (no admin but the opener has push on and a subscribed browser) does not
   count, and an opening by one opener never holds back one by another, so an admin's own opening
   cannot hide one that follows it.
6. It is sent whether or not `features.pairing` is on: with pairing off, Sensable cannot open
   the window, so any opening came from another tool.
7. The message: title `Pairing opened`; body `<transport title> is letting new devices join. If
   you did not open it, close it.`; url `/devices`; urgency normal; no tag, so each opening shows
   its own notification; not kept on screen. With push not configured (no VAPID key), nothing is
   sent.
8. The wiring: `Ingest` gets the notifier's pairing hook once services are built, as it gets
   `remote` and `automations`, and awaits it with the event and `conn.plugin.title`, as alert
   pushes are awaited inside the message they come from. The notifier reads roles through
   `Users.roles_of`, handed to it beside the allowlist.

## Scope

### In scope

1. **The event.** Zigbee2MQTT's tests: a `bridge/info` going from false to true emits one
   `PairingOpened(None)`; true then true emits nothing; the first `bridge/info` the transport
   parses, with `permit_join: true`, emits one; `permit_join` missing or not a boolean, then
   `true`, emits one; an opening after a Sensable admin's `POST
   /api/v1/transports/zigbee2mqtt/permit-join` carries that admin's email, also when
   `bridge/info` arrives before the request's answer; an opening after the record has expired,
   after a failed, timed-out or unsent request, after a request with `time` 0, or after
   pairing was turned off carries None; a second opening does
   not reuse the record.
2. **The core.** `PairingOpened` passes `Ingest._refusal` and is not counted in
   `sensable_transport_dropped_total`, and `Ingest.apply` hands it to the hook with the
   transport's title.
3. **The push.** Core tests with the throwaway transports: on `PairingOpened`, each subscribed
   admin with push on gets one send per subscription with the fields in Behavior 7, except the
   opener (in any case); an operator, a viewer, an admin with push off, an admin removed from
   the allowlist and an admin with no subscription get none; the alert filters, an exhausted
   alert cap and `features.pairing` off do not stop it; it leaves the alert cap and the
   suppressed count unchanged; a second opening within 60 seconds by the same opener sends
   nothing and is logged, and one after 60 seconds sends again; an opening that reached nobody,
   or one by another opener, does not hold back the next; with no VAPID key nothing is sent.
4. **Contract text.** transports.md's event table lists `PairingOpened`, its lead-in no longer
   says every event names a device, and its "Amended by" line points here; the `Event` union in
   `app/src/sensable/transports/__init__.py` holds it with a docstring; ADR-0015's Deferred item
   points here; `CHANGELOG.md` notes the push.

### Out of scope

- A push when pairing closes, or when an opening is extended.
- A setting to turn this push off on its own; the push switch covers it.
- Showing the window's end time in the push.
- Audit entries for the push; the opening itself is already audited when Sensable opens it.
- Telling the transport about an MQTT reconnect.

### Deferred

None.

### Assumptions

- Recipients are every admin except the opener (owner, 2026-12-18): an admin who opens pairing
  in Sensable knows; any other opening is the one worth a push.
- It follows only the push switch, not the alert filters, and is not gated on
  `features.pairing` (decided under the threshold, from #58's open questions).
- Its own limit of one per transport per minute, rather than the alert cap: an alert storm must
  not hide an opening, and a flapping window must not hide alerts.
- "Earlier message" means since the process started: the parser holds no per-connection state,
  and a reconnect replays the retained `bridge/info`, which is not a new opening.
- One record, the latest request's: two admins opening pairing within seconds of each other is
  not likely on a site this size, and the worst case is one admin missing a push about an
  opening another admin made.
- A request that only extends a window already open leaves the record unused; if the window
  closes and something else opens it within the record's 35 seconds, that opening is taken for
  the admin's. Rare, and it costs that one admin one push.
- Whether a router-scoped request (`device` in the payload) makes Zigbee2MQTT publish
  `permit_join: true` is not checked here; if it does not, the record expires unused.
- Awaited in the message loop, as alert pushes already are: an opening is a rare message.
- Only the active color runs connections, so one push per opening (blue-green-standup.md: a
  parked color opens no connection).
- The opener's email never leaves the server; the push names the transport only.

## Threat model

No new boundary. The trigger is `permit_join` from Zigbee2MQTT's `bridge/info`, which
`Bridge._bridge` already parses and keeps only when it is a boolean. The push goes to the push
services that alert pushes already use, through `Notifier.send` and its checks. Its text is fixed
apart from the transport's `title`, a constant in the transport's code.

- A `bridge/info` that flips `permit_join` again and again sends at most one push a minute per
  transport and opener (Behavior 5), and cannot consume the alert cap. An admin's own opening,
  which reaches nobody or other admins only, does not hold back the push for an opening that
  follows it.
- A stolen admin session that opens pairing through Sensable notifies every admin but the one
  whose session it is. That admin learns of it only from the audit log. This follows from the
  recipients decision (Assumptions).
