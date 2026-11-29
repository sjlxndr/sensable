---
status: accepted
date: 2026-11-28
---

# Rename devices from the zbui UI, through Zigbee2MQTT

Amends [ADR-0015](0015-pairing-from-the-zbui-ui.md), which left renaming out of scope.

## Audience

Whoever implements this feature, who uses it as the spec, and admins renaming devices. Readers of
ADR-0015 land here for the third `bridge/request/` topic the `zbui` MQTT user may write.

## Context and Problem Statement

A device that joins keeps its IEEE address as its Zigbee2MQTT friendly name, so zbui shows it as
`0x4ce175535aad0000` until someone renames it. Today that takes the Zigbee2MQTT frontend, which
ADR-0007 keeps LAN-only, or a `devices.<id>.label` line in `config/zbui.yaml` followed by an app
restart. The requirement as stated by the owner: rename a device from the zbui UI.

The name is stored in Zigbee2MQTT, not in zbui, so there is one name everywhere: zbui, the
Zigbee2MQTT frontend and MQTT topics. zbui already follows a rename made
elsewhere: it keys devices by IEEE address (ADR-0001) and `Registry.apply_catalog` moves the
device to its new name when `bridge/devices` arrives.

What Zigbee2MQTT 2.14.3 (the pinned image) does with `bridge/request/device/rename`
(`Bridge.renameEntity` in `lib/extension/bridge.ts`, `changeFriendlyName` in
`lib/util/settings.ts`, `validateFriendlyName` in `lib/util/utils.ts`):

* The payload is `{"from": <name or IEEE>, "to": <new name>, "transaction": <id>}`. `to` is
  trimmed.
* It refuses a name that is empty, starts or ends with `/`, contains a control character, ends
  with `/` and optional digits, or contains `+` or `#`. It also refuses a name that matches any
  device or group by name or id (`friendly_name '<x>' is already in use`): another device's
  friendly name, the device's own current name, any device's IEEE address (its own included)
  and a group's numeric id.
* On success it saves the name, publishes an empty retained message to the old state topic
  (and to the old availability topic when availability is enabled), republishes
  `bridge/devices` and the device's state, then answers on `bridge/response/device/rename` with
  `{"data": {"from", "to", "homeassistant_rename"}, "status": "ok", "transaction"}`. On failure
  it answers `{"data": {}, "status": "error", "error": <message>, "transaction"}`.
* zbui's ingest ignores empty payloads, so the cleared old topics do not create a placeholder
  device.

## Decision Drivers

* One name per device, held where Zigbee2MQTT already keeps it.
* ADR-0012: each MQTT client gets the narrowest ACL its features need.
* ADR-0015 designs a request/reply path to Zigbee2MQTT's bridge API (transaction ids, matched
  responses, a timeout) that is not built yet. Rename needs the same path.

### Where these conflict

* **Rename breaks references by name.** `config/zbui.yaml` may name the device by its friendly
  name (`devices.<name>`, `alerts.rules[].match.device`, `panels[].compare.device`). Those stop
  matching after a rename, and zbui cannot edit the file (it is mounted read-only). References
  by IEEE address keep working. The UI lists the affected references before the rename; it does
  not refuse.
* **Other MQTT consumers.** Anything else subscribed to `<base>/<old name>` stops receiving
  state. zbui cannot see those consumers, which is one reason this is an admin action.
* **A config label hides the new name.** `devices.<key>.label` (keyed by friendly name or IEEE
  address) wins over the friendly name in zbui, so a rename can look like it did nothing. The UI
  says so.
* **Two validators.** zbui checks the name before sending, so most errors come back as a field
  error rather than a round trip, and Zigbee2MQTT checks it again. zbui adds one rule of its own
  (at most two `/`, so device commands stay inside the `/set` ACL). If the two ever disagree,
  Zigbee2MQTT's answer is shown.

## Considered Options

* Rename in Zigbee2MQTT from the zbui UI
* A zbui-only label stored in zbui's database
* No UI: keep the Zigbee2MQTT frontend and `devices.<id>.label`

## Decision Outcome

Chosen option: "Rename in Zigbee2MQTT from the zbui UI". The name the owner wants to replace is
Zigbee2MQTT's, so changing it there fixes every place it shows. A database label would leave the
IEEE address in Zigbee2MQTT and in topics, and add a second label store beside the config.

### Consequences

* `PUT /api/v1/devices/{device_id}/name` with `{"name": "<new name>"}`, for the `admin` role.
* The `zbui` MQTT user gains write access to `<base>/bridge/request/device/rename`.
* A request/reply helper in ingest publishes a bridge request with a fresh `transaction` id and
  waits for the `bridge/response/...` message carrying that id. ADR-0015's endpoints, when
  built, use it too.
* Every successful rename is written to the audit log.

## Scope

### In scope

Acceptance criteria:

1. An admin can rename a device from its device page. The API publishes
   `<base>/bridge/request/device/rename` with `from` set to the device's IEEE address, `to` set
   to the trimmed new name, and a `transaction` id, then answers 200 with `{"from": <old name>,
   "to": <new name>}` once Zigbee2MQTT's response with that transaction id has `status: ok`.
2. A Zigbee2MQTT response with `status: error` answers 409, with Zigbee2MQTT's `error` text in
   the problem detail. No matching response within 10 seconds answers 504. MQTT not connected
   answers 503.
3. A response is matched to its request by `transaction` alone. A response with another id, or
   none, does not complete the request.
4. The trimmed name is refused with 422, before anything is published, when it: is empty; is
   longer than 255 characters; starts or ends with `/`; contains a control character; ends with
   `/` and optional digits; contains `+` or `#`; contains more than two `/`; or equals the
   device's current name.
5. A name another device in Zigbee2MQTT's device list already has is refused with 409 before
   anything is published.
6. A device that is not in Zigbee2MQTT's device list (a placeholder `unknown-...` id, or one
   removed from Zigbee2MQTT) is refused with 409.
7. A successful rename is audited as `device.rename` with `{"from", "to"}` and the principal's
   email.
8. After a rename the device keeps its id, history and page URL, and the UI shows the new name
   without a reload (the existing `catalog` SSE event reloads the device list).
9. `DeviceOut` gains `name_refs`: the config paths that name the device by its current friendly
   name, not its IEEE address. The paths are `devices.<name>`,
   `alerts.rules.<rule id>.match.device` and `devices.<key>.panels.<panel id>.compare.device`,
   where `<key>` is the entry holding the panel. A device whose friendly name is still
   its IEEE address has none, since those references keep matching by IEEE address. The rename
   form lists them with a warning that they stop matching.
10. When the device has a config label, the rename form says the label keeps showing in zbui.
11. The rename control is shown only to admins and only for devices in Zigbee2MQTT's device list.
    It meets WCAG 2.2 AA: the input has a visible label, errors are announced, and focus moves
    to the input when the form opens and back to the button when it closes.
12. The generated Mosquitto ACL grants the `zbui` user write to
    `<base>/bridge/request/device/rename`, and the security baseline in `docs/architecture.md`
    lists it.

### Out of scope

* Renaming groups.
* `homeassistant_rename`: setup disables Zigbee2MQTT's Home Assistant integration.
* Editing `config/zbui.yaml` to follow a rename. The file is the operator's and is mounted
  read-only.
* Renaming from the `./zbui` CLI, and Zigbee2MQTT's `last: true` form (rename the last device to
  join).
* ADR-0015's pairing and removal endpoints, which reuse the request/reply helper later.

### Deferred

(none)

### Assumptions

* `admin`, not `operator`: a rename changes MQTT topics that other consumers may subscribe to,
  which is a change to the network's interface rather than a command to one device.
* No feature flag, unlike ADR-0010 and ADR-0015: a bad rename is undone by renaming back, and
  needs no physical access to the device.
* `from` is the IEEE address, which is unambiguous where a friendly name could match a group.
* 10-second timeout: a rename is a settings write and a few publishes, with no radio traffic.
* Only a confirmed rename is audited; a refused or timed-out one changed nothing.
* The device's own current name is refused by zbui (422) rather than sent for Zigbee2MQTT to
  answer "already in use", which would read as a conflict with another device.
* References by name are warned about, not refused: a rename that breaks a config reference is a
  choice the admin can make, and fixing the config is theirs.
* The more-than-two-`/` rule matches the ACL's `<base>/+/set`, `<base>/+/+/set` and
  `<base>/+/+/+/set` grants, so a renamed device can still be commanded.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the new endpoint, from users signed in through Pomerium.
* `bridge/response/device/rename` payloads from Zigbee2MQTT, read over MQTT; any client with
  write access to `<base>/#` could publish one.
* The new name, typed by an admin, which becomes an MQTT topic segment for every consumer.

What must be refused, each with its own test:

1. A viewer or operator calling the endpoint: 403.
2. The request without the CSRF header: 403, via the existing middleware.
3. Each invalid name in criterion 4: 422, and nothing published.
4. A device id not in the registry: 404.
5. A response whose `transaction` is not the request's: ignored, so the request times out.
6. A publish by the `zbui` MQTT user to any `bridge/request/` topic other than the ones granted:
   the generated ACL does not allow it.

CI already runs secret scanning (gitleaks) and an npm audit. The missing Python dependency audit
is tracked in issue #38.
