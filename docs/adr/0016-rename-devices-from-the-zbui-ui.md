---
status: accepted
date: 2026-11-28
---

# Rename devices from the zbui UI, through Zigbee2MQTT

Amends [ADR-0015](0015-pairing-from-the-zbui-ui.md), which left renaming out of scope. Amended
by [ADR-0024](0024-device-labels-in-zbui.md), which keeps device labels in zbui's database
beside renaming.

## Audience

Whoever implements this feature, who uses it as the spec, and admins renaming devices. Readers of
ADR-0015 land here for the third `bridge/request/` topic the `zbui` MQTT user may write.

## Context and Problem Statement

A device that joins keeps its IEEE address as its Zigbee2MQTT friendly name, so zbui shows it as
`0x4ce175535aad0000` until someone renames it. Today that takes the Zigbee2MQTT frontend, which
ADR-0007 keeps LAN-only, or a `devices.<key>.label` line in `config/zbui.yaml` followed by an app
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
  device. The availability under the new name follows `bridge/devices`: the availability
  listener publishes it only once the broker has acknowledged the cleared old topic, by which
  time the rename has sent `bridge/devices`.

## Decision Drivers

* One name per device, held where Zigbee2MQTT already keeps it.
* ADR-0012 gives each MQTT client "a separate user and ACL", and ADR-0015 keeps the `zbui` user's
  grants as narrow as each feature allows.
* Rename needs a request/reply path to Zigbee2MQTT's bridge API (transaction ids, matched
  responses, a timeout), the same path ADR-0015's pairing and removal use.

### Where these conflict

* **Rename breaks references by name.** `config/zbui.yaml` may name the device by its friendly
  name (`devices.<name>`, `alerts.rules[].match.device`, `panels[].compare.device`). Those stop
  matching after a rename, and zbui cannot edit the file (it is mounted read-only). A
  `devices.<name>` entry going stale drops all its settings (label, location, hidden,
  stale_after, panels), and a `devices.<IEEE>` entry, if there is one, takes over, since
  `Device.override` prefers the name key. References by IEEE address keep working. The form
  lists the affected references before the rename; it does not refuse.
* **Other MQTT consumers.** Anything else subscribed to `<base>/<old name>` stops receiving
  state. zbui cannot see those consumers, which is one reason this is an admin action.
* **A label keyed by IEEE address hides the new name.** `devices.<IEEE>.label` wins over the
  friendly name in zbui once no name-keyed entry does, so a rename can look like it did nothing.
  The form says so.
* **Two validators.** zbui checks the name before sending, so the common mistakes come back as a
  field error rather than a round trip, and Zigbee2MQTT checks it again. zbui's rules are a
  superset of Zigbee2MQTT's syntax rules (criterion 4) plus a pre-check for names other catalog
  devices hold (criterion 5). Collisions zbui cannot see, such as a group's name or id, come back
  from Zigbee2MQTT.
* **A rename looks like a state report.** Zigbee2MQTT republishes the device's cached state under
  the new name (`publishEntityState`). Taken as a fresh report, it would resolve a firing stale
  alert. zbui's ingest recognizes it by its unchanged `last_seen` and values and ignores it
  ([republished-state spec](../specs/republished-state.md), #54). Availability is republished as
  it is, so an offline device stays offline.

## Considered Options

* Rename in Zigbee2MQTT from the zbui UI
* A zbui-only label stored in zbui's database
* No UI: keep the Zigbee2MQTT frontend and `devices.<key>.label`

## Decision Outcome

Chosen option: "Rename in Zigbee2MQTT from the zbui UI". The name the owner wants to replace is
Zigbee2MQTT's, so changing it there fixes every place it shows. A database label would leave the
IEEE address in Zigbee2MQTT and in topics, and add a second label store beside the config.

### Consequences

* `GET /api/v1/devices/{device_id}/name` returns the current name and the config references to
  it; `PUT` on the same path renames. Both are for the `admin` role.
* The `zbui` MQTT user gains write access to `<base>/bridge/request/device/rename`. An existing
  install needs a rebuilt image, setup to rewrite the ACL and Mosquitto to restart and read it:
  `./zbui build` then `./zbui up` does all three (`./zbui up` recreates Mosquitto when the ACL
  changes, PR #45). Until Mosquitto has read the new ACL it drops the request without telling
  the client (MQTT 3.1.1), so the rename times out.
* A request/reply helper in ingest publishes a bridge request with a fresh `transaction` id and
  waits for the message on the matching `bridge/response/...` topic carrying that id. ADR-0015's
  pairing and removal endpoints use the same helper, each request with its own timeout.
* Every rename request zbui publishes is written to the audit log with its outcome.

## Scope

### In scope

Acceptance criteria:

1. An admin can rename a device from its device page. `PUT /devices/{device_id}/name` with
   `{"name": "<new name>"}` publishes `<base>/bridge/request/device/rename` with `from` set to
   the device's IEEE address, `to` set to the trimmed new name, and a `transaction` id. It answers
   200 with `{"from": <old name>, "to": <new name>}` once Zigbee2MQTT's response with that
   transaction id has `status: ok`.
2. A Zigbee2MQTT response with `status: error` answers 409, with Zigbee2MQTT's `error` text in
   the problem detail. No matching response within 10 seconds answers 504, with a detail that
   names `./zbui build` then `./zbui up` as the fix after an upgrade. MQTT not connected, or the
   publish failing, answers 503.
3. A response completes a request only when it arrives on the response topic for that request
   (`<base>/bridge/response/device/rename` for `<base>/bridge/request/device/rename`) and
   carries the request's `transaction`. A response on another topic, with another
   id, or with none, does not complete it.
4. The name is trimmed of the whitespace Python's `str.strip()` removes plus U+FEFF, a superset
   of what JavaScript's `trim()` removes, so Zigbee2MQTT's own trim leaves it unchanged. (This
   also trims U+001C to U+001F and U+0085 at the ends, which the control-character rule would
   otherwise refuse.) The trimmed name is refused with 422, before anything is published, when it:
   * is empty, or longer than 255 characters (the `devices.friendly_name` column);
   * starts or ends with `/`, ends with `/` and optional ASCII digits (`/[0-9]*$`), or contains
     `+` or `#`;
   * contains a code point in U+0000 to U+001F, U+007F to U+009F or U+FDD0 to U+FDEF, or
     U+FFFE or U+FFFF (Zigbee2MQTT's `containsControlCharacter`);
   * contains more than two `/`;
   * is `bridge` or starts with `bridge/` (Zigbee2MQTT's own namespace, which `Ingest.handle`
     routes to the bridge handler), ends with `/set`, `/get` or `/availability`, or contains
     `/set/` (topics `Ingest.handle` ignores or reads as availability);
   * equals the device's current friendly name.
5. A name equal (exact, case-sensitive) to the friendly name of another device in Zigbee2MQTT's
   device list (`in_catalog`, hidden ones included), or to the IEEE address of any such device
   including this one, is refused with 409 before anything is published. Removed devices and
   placeholders do not count. Criterion 4 is checked first, so a name that fails both answers
   422.
6. A device that is not in Zigbee2MQTT's device list (a placeholder `unknown-...` id, or one
   removed from Zigbee2MQTT) is refused with 409.
7. Every published rename request is audited as `device.rename` with the principal's email and
   `{"from", "to", "result"}`, where `result` is `ok`, `error` or `timeout`. A timeout is
   audited because Zigbee2MQTT saves the name before it answers, so it may have applied. A
   request refused before publishing, or whose publish fails (503), is not audited.
8. After a rename the device keeps its id, history and page URL, and the UI shows the new name
   without a reload (the existing `catalog` SSE event reloads the device list).
9. `GET /devices/{device_id}/name` answers `{"name": <friendly name>, "name_refs": [...],
   "id_label": <label or null>}`.
   `name_refs` holds the config paths that name the device by its current friendly name rather
   than its IEEE address: `devices.<name>`, `alerts.rules.<rule id>.match.device` and
   `devices.<key>.panels.<panel id>.compare.device`, where `<key>` is the entry holding the
   panel. A device whose friendly name is still its IEEE address has none, since those
   references keep matching by IEEE address. The rename form lists them with a warning that
   they stop matching. Since panels moved to locations
   ([docs/specs/location-panels.md](../specs/location-panels.md)), the panel paths are
   `panels.<panel id>.settings.device` and `panels.<panel id>.settings.compare.device`. Since
   chart panels replaced cycles panels ([docs/specs/chart-panel.md](../specs/chart-panel.md)),
   they are `panels.<panel id>.settings.lines.<n>.device` and
   `panels.<panel id>.settings.shade.<n>`.
10. `id_label` is `devices.<IEEE>.label`, or null. When it is set, the rename form says that
    label is what zbui shows after the rename.
11. The rename control is shown only to admins and only for devices in Zigbee2MQTT's device list.
    It meets WCAG 2.2 AA: the input has a visible label, errors are announced, and focus moves
    to the input when the form opens and back to the button when it closes.
12. The generated Mosquitto ACL grants the `zbui` user write to
    `<base>/bridge/request/device/rename`. The security baseline in `docs/architecture.md` lists
    the `zbui` user as read `zigbee2mqtt/#`, write `zigbee2mqtt/+/set`, `zigbee2mqtt/+/+/set`,
    `zigbee2mqtt/+/+/+/set` and `zigbee2mqtt/bridge/request/device/rename`.
13. Names and Zigbee2MQTT's error text are rendered as text, never as markup.
14. Both routes answer 403 to a viewer or operator, the `PUT` answers 403 without the CSRF
    header, and both answer 404 for a device id not in the registry or hidden.

### Out of scope

* Renaming groups.
* `homeassistant_rename`: setup disables Zigbee2MQTT's Home Assistant integration.
* Editing `config/zbui.yaml` to follow a rename. The file is the operator's and is mounted
  read-only.
* Renaming from the `./zbui` CLI, and Zigbee2MQTT's `last: true` form (rename the last device to
  join).
* Hidden devices (`devices.<key>.hidden`): every device route answers 404 for them, and so do
  these.
* ADR-0015's pairing and removal endpoints, built separately (PR #52) on the same helper.

### Deferred

None. The republished state (#54) is handled by the
[republished-state spec](../specs/republished-state.md). Availability under the new name does
not arrive before `bridge/devices` (#55, closed with the evidence).

### Assumptions

* `admin`, not `operator`: a rename changes MQTT topics that other consumers may subscribe to,
  which is a change to the network's interface rather than a command to one device.
* No feature flag, unlike ADR-0010 and ADR-0015: a bad rename is fixed by renaming again, with
  no physical access to the device. Undoing a device's first rename takes a new name rather
  than the old one, since the old one is the IEEE address, which is refused.
* `from` is the IEEE address, which is unambiguous where a friendly name could match a group.
* 10-second timeout: a rename is a settings write and a few publishes, with no radio traffic.
* Every Zigbee2MQTT error maps to 409. zbui's pre-checks catch malformed input, so an error that
  gets through is a state conflict zbui could not see (a group's name, a device removed
  meanwhile); a payload zbui built wrongly would be a bug that tests catch, not a client error.
* The device's own current name is refused by zbui (422) rather than sent for Zigbee2MQTT to
  answer "already in use", which would read as a conflict with another device.
* The 255-character cap is zbui's: Zigbee2MQTT has none, and the `devices.friendly_name` column
  holds 255.
* The more-than-two-`/` rule matches the ACL's `<base>/+/set`, `<base>/+/+/set` and
  `<base>/+/+/+/set` grants, so a renamed device can still be commanded.
* References by name are warned about, not refused: a rename that breaks a config reference is a
  choice the admin can make, and fixing the config is theirs.
* A 200 means the registry already has the new name. Zigbee2MQTT publishes `bridge/devices`
  before the response, both at its default QoS 0, Mosquitto keeps one publisher's order for a
  subscriber, and `Ingest.run` handles messages one at a time, resolving the waiting request from
  inside that loop.
* `name_refs` is on an admin-only route rather than `DeviceOut`, so config paths and rule ids
  are not shown to viewers.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the two routes, from users signed in through Pomerium.
* `bridge/response/device/rename` payloads from Zigbee2MQTT, read over MQTT; any client with
  write access to `<base>/#` could publish one.
* The new name, typed by an admin, which becomes an MQTT topic segment for every consumer, and
  Zigbee2MQTT's error text, which echoes it.

What must be refused, each with its own test:

1. A viewer or operator calling either route: 403.
2. The `PUT` without the CSRF header: 403, via the existing middleware.
3. Each invalid name in criterion 4: 422, and nothing published.
4. A device id not in the registry: 404.
5. A response on the wrong topic or with the wrong `transaction`: ignored, so the request times
   out.
6. A publish by the `zbui` MQTT user to any `bridge/request/` topic that Zigbee2MQTT acts on,
   other than the ones granted: the generated ACL does not allow it.
7. A name or error text rendered as markup: `web/src` uses no `{@html` and no `innerHTML`,
   asserted on source because the property is textual.

CI already runs secret scanning (gitleaks) and an npm audit. The missing Python dependency audit
is tracked in issue #38.
