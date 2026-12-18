---
status: accepted
date: 2026-11-28
---

# Pair and remove devices from the zbui UI, alongside the Zigbee2MQTT frontend

Amends [ADR-0007](0007-z2m-frontend-lan-only.md).

Amended by [docs/plans/configurability.md](../plans/configurability.md), decision D5:
`features.pairing` stays off by default, but an admin turns it on from the zbui UI rather than
in `config/zbui.yaml`.

Amended by [ADR-0016](0016-rename-devices-from-the-zbui-ui.md): renaming devices is also available
in the zbui UI, with a third `bridge/request/` grant.

Amended by [ADR-0022](0022-device-administration-from-the-zbui-ui.md): re-interview and
reconfigure are also available in the zbui UI, with two more `bridge/request/` grants
([docs/specs/z2m-maintenance.md](../specs/z2m-maintenance.md)).

Amended by [ADR-0031](0031-firmware-updates-as-a-transport-capability.md): OTA firmware
updates are also available in the Sensable UI, behind their own flag, off by default.

## Audience

Whoever implements this feature, who uses it as the spec, and operators deciding whether to turn
it on. Contributors reading ADR-0007 land here for the pairing part of its reasoning.

## Context and Problem Statement

Today a device joins through `./zbui pair` or the Zigbee2MQTT frontend. ADR-0007 keeps that
frontend LAN-only by default, with an admin-only route as an opt-in, because it can do
everything to the network: permit join, remove devices, push OTA firmware, read the network
key. Pairing in practice means standing next to the device with a phone, often outside, and
the zbui PWA is the app already on that phone. Opening a second app with its own token, or
turning on the full-control route, for one button is the wrong trade.

The requirement is **both**: pairing and removal from the zbui UI, and the Zigbee2MQTT frontend
kept as it is for everything else and as a second way to pair.

## Decision Drivers

* Pairing needs physical presence at the device, not at a LAN-attached computer.
* ADR-0007: full network control is not exposed remotely by default.
* ADR-0010 shipped device control off by default because it "increases the impact of a bug or
  stolen session". Pairing and removal raise that impact in the same way.
* ADR-0012 gives each MQTT client "a separate user and ACL". The new grant should be as narrow as
  the feature allows.

### Where these conflict

* **Two controls for one switch.** The zbui UI, the Z2M frontend and `./zbui pair` can all open
  and close permit join. zbui must show the state Zigbee2MQTT reports, never a state it
  remembers sending.
* **Remote reach against ADR-0007.** The zbui UI is reachable wherever Pomerium is, so this puts
  some network control behind the public route. It is held to a narrow subset (permit join and
  remove, not OTA, keys, settings or bindings), the `admin` role, and a feature flag.
* **Off by default against convenience.** Following ADR-0010 means an operator has to set one
  config line before the button appears. That cost is accepted.
* **Removing a sleeping device.** Zigbee2MQTT can only *ask* a device to leave, and a battery
  device may not answer before the request times out. A force remove deletes it from the database
  only, and the device keeps the network key until it is factory reset. The UI has to offer the
  second without hiding what it does.

## Considered Options

* Z2M frontend only (ADR-0007 as it stands)
* zbui UI for pairing and removal, Z2M frontend kept for everything (both)
* zbui UI for all network administration, Z2M frontend removed

## Decision Outcome

Chosen option: "zbui UI for pairing and removal, Z2M frontend kept for everything". It puts the
two tasks that need someone at the device in the app they already have open, without exposing
the rest of the network's controls. Moving all administration into zbui would reimplement OTA,
bindings, groups and network settings that Zigbee2MQTT already does well.

ADR-0007 still holds in full for the Zigbee2MQTT frontend: LAN-only by default, the admin route
opt-in. What this amends is the pairing part of its reasoning: pairing no longer has to go
through that frontend.

### Consequences

* New flag `features.pairing`, default `false`. With it off, the endpoints answer 403 and the UI
  shows nothing for them.
* Both actions need the `admin` role, the role ADR-0007 already gives the Z2M route.
* The `zbui` MQTT user gains write access to two topics, `<base>/bridge/request/permit_join` and
  `<base>/bridge/request/device/remove`, beside ADR-0016's `<base>/bridge/request/device/rename`,
  and not `<base>/bridge/request/#`. Its existing read on `<base>/#` already covers
  `bridge/response/...` and `bridge/event`. The grant does not depend on the flag, matching how
  `<base>/+/set` is granted whatever `features.control` says.
* Requests carry a `transaction` id, and the API answers with Zigbee2MQTT's matching
  `bridge/response/...` (`ok` or its `error`), or a timeout error if none arrives.
* Permit join state comes from `bridge/info` (`permit_join`, `permit_join_end`), which
  Zigbee2MQTT republishes when it changes. It reaches the UI over SSE, so a join opened from the
  Z2M frontend or the CLI shows up too.
* Join and interview progress (`device_joined`, `device_interview`, `device_leave` on
  `bridge/event`) is relayed over SSE so the person pairing sees the device arrive.
* Every request is written to the audit log with the principal's email.
* The Z2M frontend and `./zbui pair` keep working unchanged.

## Scope

### In scope

Acceptance criteria:

1. An admin can open permit join for 1 to 254 seconds, network-wide or through one router
   (Zigbee2MQTT's `device` field), and close it early.
2. The UI shows whether permit join is open and counts down to `permit_join_end`, whichever tool
   opened it.
3. While permit join is open, the UI lists devices joining and their interview result.
4. An admin can remove a device. A failed remove offers force remove, with a confirmation that
   says the device keeps the network key until it is factory reset.
5. Each action is audited (`bridge.permit_join`, `device.remove`) with the principal's email.
6. The generated Mosquitto ACL grants the `zbui` user write to those two request topics and to no
   other `bridge/request/` topic that Zigbee2MQTT acts on, besides `device/rename` (ADR-0016)
   and `device/interview` and `device/configure` (ADR-0022).
   (The existing `/set` wildcards also match a name like `bridge/request/set`, which is not a
   Zigbee2MQTT request topic.)
7. The security baseline in `docs/architecture.md` lists the two request topics in the `zbui`
   user's ACL, beside ADR-0016's `device/rename` and ADR-0022's `device/interview` and
   `device/configure`.

### Out of scope

* Renaming devices, decided separately in [ADR-0016](0016-rename-devices-from-the-zbui-ui.md).
* `block`, `keep_config` and `clear_cache` on remove; OTA, bindings and groups. These stay in
  the Z2M frontend. Reconfigure and re-interview, kept here at first, moved to the zbui UI with
  [ADR-0022](0022-device-administration-from-the-zbui-ui.md).
* Changes to the Z2M frontend's exposure (ADR-0007).

### Deferred

* A push notification to admins when permit join opens
  ([#58](https://github.com/sjlxndr/zbui/issues/58)); settled by
  [pairing-push.md](../specs/pairing-push.md).

### Assumptions

* A flag rather than the `admin` role alone: a stolen admin session could unpair every device,
  and re-pairing needs physical access. That is the stolen-session impact ADR-0010 gated behind
  a flag, and worse here.
* One widened MQTT user rather than a second one: both credentials would sit in the same process,
  so a second user adds a connection without adding separation.
* Admin rather than operator: opening the network to new devices changes what the network is,
  which is more than commanding a device on it.
* Endpoints: `POST /api/v1/bridge/permit-join` (`time`, optional `device` as an id or friendly
  name), `DELETE /api/v1/bridge/permit-join`, `DELETE /api/v1/devices/{id}` with `?force=true`.
  A Zigbee2MQTT `error` answers 502 with its text, no answer within 30 s answers 504, and MQTT
  being down answers 503 without an audit entry, since nothing was sent.
* A remove names the device by IEEE address; a permit join through a router names it by friendly
  name, the form Zigbee2MQTT's docs give for that field.
* `permit_join_end` is epoch milliseconds in zigbee-herdsman's code (`Date.now() + time * 1000`),
  although Zigbee2MQTT's docs show a seconds-sized example. The API turns it into RFC 3339.
* The `bridge` live event carries the bridge state and every `bridge/info` field zbui keeps, so
  permit join changes reach the UI through the event that already carried the bridge state.
* The simulator answers both requests and can fake a join, so the feature can be exercised on
  the dev stack without a coordinator.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the new endpoints, from users signed in through Pomerium.
* Zigbee devices that join while permit join is open, from anyone in radio range.
* `bridge/event` and `bridge/response/...` payloads, which carry device-supplied names, models and
  vendors from those devices.

What must be refused, each with its own test:

1. A viewer or operator calling either endpoint: 403.
2. Either endpoint with `features.pairing` off: 403.
3. A mutating request without the CSRF header: 403, via the existing middleware.
4. A permit join time outside 1 to 254 seconds: 422.
5. A permit join `device` that is not a router in the catalog: 422.
6. A remove for a device id not in the catalog: 404.
7. A publish by the `zbui` MQTT user to any other `bridge/request/` topic than these two,
   ADR-0016's `device/rename` and ADR-0022's `device/interview` and `device/configure`, such as
   `bridge/request/options`: the generated ACL does not allow it.
8. Device-supplied strings from `bridge/event` rendered as markup: they are shown as text only.

CI already runs secret scanning (gitleaks) and an npm audit. The missing Python dependency audit
is tracked in issue #38.
