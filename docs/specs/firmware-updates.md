# Spec: firmware updates through the transport contract

Status: implemented (PR #219); the pill as a link, implemented (PR #229); not underlined, implemented (PR #231).

Implements [ADR-0031](../adr/0031-firmware-updates-as-a-transport-capability.md):
firmware updates as an optional transport capability with one update status shape, Zigbee2MQTT
first, behind a feature flag off by default, and a `firmware-update` alert off by default. Amends
[alerts-switch.md](alerts-switch.md), [alerts-per-device.md](alerts-per-device.md),
[user-prefs.md](user-prefs.md) and [alerts-unplaced-devices.md](alerts-unplaced-devices.md) (a
fourth built-in alert), [features-switch.md](features-switch.md) (a fourth feature) and
[z2m-maintenance.md](z2m-maintenance.md) (its Threat model refusal 6 counts seven `bridge/request/`
topics).

Amended by [reads-and-live-events.md](reads-and-live-events.md): a read keeps a request the page
changed while the read was in flight (Behavior 12), and a device read keeps the status a
`firmware` event set while the read was in flight (Behavior 20).

## Audience

Whoever implements this, who takes the contract, the behaviors and the criteria from here; the
owner, who reviews the behavior before any test is written; and whoever adds a transport later
and needs to know what offering firmware updates takes.

## Constraints and where they conflict

* **One interface, one implementation.** Only Zigbee2MQTT implements `firmware` now. The contract
  below is checked on paper against Tasmota's supplied-image flow (`OtaUrl` then `Upgrade 1`):
  its status would come from its own state messages through the same `firmware(device)` call,
  and a supplied image would be one more argument to `update`, which ADR-0031 defers. Nothing
  here assumes the transport finds the image itself except Zigbee2MQTT's own implementation.
* **ADR-0031 first said the transport reports the status "as events".** This spec has the
  transport compute it from the device's stored state instead (`firmware(device)`, below).
  Zigbee2MQTT already puts the status in the device's state, which Sensable stores and reloads at
  start (`last_state`), so the status survives a restart with no new storage. A transport whose
  status arrives on its own topic carries it in a `Report`, as any value is. ADR-0031 is amended
  to say so.
* **ADR-0031 first listed `failed` among the states.** Zigbee2MQTT documents four `update` states
  (`idle`, `available`, `scheduled`, `updating`) and none for a failure. A failure is the
  outcome of a request Sensable sent (Behavior 9), not a state of the device; ADR-0031 is
  amended to say so.
* **An update outlasts every request timeout.** Zigbee2MQTT answers `ota_update/update` once the
  update finishes, which its documentation puts at 10 to 100 minutes. Both routes answer 202 at
  once and the request is tracked in the background, as maintenance-tracking.md does for
  re-interview and reconfigure, with a limit long enough for an update.
* **A sleeping device does not answer.** Zigbee2MQTT's documentation says to wake a device that
  does not respond right before a check or an update, and that battery devices usually need it.
  The controls say so; Sensable does not schedule (Out of scope).
* **Zigbee2MQTT's request takes a firmware source.** `ota_update/update` accepts a `url` (an
  index, a firmware file or hex data) besides the device's `id`. ADR-0031 defers supplied
  images, so Sensable sends the `id` and nothing else (Threat model).
* **The flag covers acting, not reading.** The status and the alert read only what the device
  already reports, so they work with the flag off (ADR-0031, Decided).
* **The alerts re-evaluate at start before transports exist.** `build_services` in
  `app/src/sensable/api/app.py` runs the alert engine's rescope before it builds the transports.
  The statuses are computed once the transports are built, and the alert is settled for them
  then (Behaviors 13 and 16), so that order stays.

## Terms

* **Status**: what a device says about its firmware, in the neutral shape (Behavior 1).
* **Request**: one check or update Sensable sent, tracked until it ends (Behaviors 7 to 11).
* **Check**: asking the transport whether an update is available for one device.
* **Update**: asking the transport to install the available update on one device.

## Behavior

### The contract

1. `app/src/sensable/transports/__init__.py` gains `Capability.firmware` and a frozen dataclass
   `FirmwareStatus`:

   | Field | Type | Meaning |
   |---|---|---|
   | `state` | `current`, `available`, `scheduled` or `updating` | No update known; one is available; one starts at the device's next check; one is running |
   | `installed` | string of at most 64 characters, or null | The version installed, as the transport gives it |
   | `available` | string of at most 64 characters, or null | The version on offer, as the transport gives it |
   | `progress` | number 0 to 100, or null | While `updating` |
   | `remaining` | whole seconds, or null | While `updating`: the transport's estimate |
   | `notes` | string of at most 2000 characters, or null | The release notes of the version on offer |
   | `source` | string of at most 2000 characters, or null | Where the version on offer comes from |

2. And a protocol `Updates`, beside `Renames` and `Removes`, for a transport with `firmware`:
   * `firmware(device) -> FirmwareStatus | None`: the device's status, computed from
     `device.state`; None when the device reports none. Performs no I/O.
   * `async check(device) -> Awaitable[FirmwareAnswer]` and
     `async update(device) -> Awaitable[FirmwareAnswer]`: publish the request and hand back its
     pending answer, as `bridge_send` does. `FirmwareAnswer` is `ok: bool`, `error: str | None`,
     and for a check `update_available: bool | None`. They raise `RuntimeError` when the request
     cannot be sent, and nothing else. Neither waits for the answer. The core never calls them
     for a device its transport does not list (Behavior 7).
3. The capability table in [transports.md](transports.md) gains `firmware`: yes for
   `zigbee2mqtt`, no for the others; its method table gains the three calls. The `bench` test
   transport in `app/tests/transports/`, which declares every capability, implements `Updates`
   with answers its tests set.

### Zigbee2MQTT

4. `firmware(device)` reads `device.state["update"]`. It answers None unless that is an object
   whose `state` is `idle` (read as `current`), `available`, `scheduled` or `updating`. Then:
   `installed` from `installed_version` and `available` from `latest_version`, each a string, or
   a finite number other than a boolean given as a string, cut to 64 characters; `progress` from
   `progress` and `remaining` from `remaining`, each a finite number other than a boolean, kept
   only while `updating`, `progress` clamped to 0 to 100 and `remaining` rounded to whole seconds
   at 0 or more; `notes` from `latest_release_notes` and `source` from `latest_source`, each a
   string cut to 2000 characters. A field of any other type is null. A sensor's `update` as
   captured by the owner (2026-12-09):
   `{"installed_version":4101,"latest_version":4103,"state":"available","latest_release_notes":"1. Optimized power consumption...","latest_source":"https://raw.githubusercontent.com/Koenkk/zigbee-OTA/master/images/Sonoff/SN-TLSR8656-02B-01-v1.0.7.ota"}`.
5. `check` publishes `<base>/bridge/request/device/ota_update/check` and `update` publishes
   `<base>/bridge/request/device/ota_update/update`, each with the payload
   `{"id": <IEEE address>, "transaction": ...}` and no other key. The answer is matched by
   `transaction`, as `bridge_send` does. `ok` is `status == "ok"`; `error` is the answer's
   `error` when a string, cut to 2000 characters, else `request failed`; a check's
   `update_available` is `data.update_available` when a boolean, else null.
6. `./sensable setup` grants the `sensable` MQTT user write on exactly those two topics, beside
   the five it has, and no other `bridge/request/` topic.

### Requests

7. `POST /devices/{id}/firmware/check` and `POST /devices/{id}/firmware/update` refuse, in this
   order: without the admin role, 403; with `features.firmware` off, 403 "firmware updates are
   disabled (features.firmware)", as `require_pairing` answers; a device unknown or hidden, 404; a
   device whose transport is off or lacks `firmware`, 409 (`require_transport`); a device its
   transport does not list (`in_catalog` false), 409 "This device is not in its transport's
   device list"; for `update` only, by the device's held status (Behavior 13): `updating`, 409
   "This device is already updating"; `scheduled`, 409 "An update is already scheduled for this
   device"; `current` or none, 409 "No update is available for this device: check first"; then
   a device with a pending request of either kind, 409 "A firmware check or update of this
   device is still running: wait for it to finish". A check is refused by no status. The last
   check reserves the device with no await before it, as maintenance-tracking.md's Behavior 1
   does, and every exit that does not record the request releases it.
8. They then write one audit entry, action `device.firmware_check` or `device.firmware_update`,
   the device ID as target, detail `{}` for a check and `{"from": installed, "to": available}`
   for an update, before the publish; call the transport; and on success record the request as
   pending and answer 202 with it, with no await between the two. `RuntimeError` answers 503 and
   records nothing, the audit entry standing, as maintenance-tracking.md's Behavior 6 has it.
9. A request ends `ok` when the answer is `ok`, `error` with the answer's text when it is not,
   and `unknown` when its limit passes first: 600 s for a check, 3 h for an update. A later
   answer is ignored. Nothing is sent again. The outcome is logged, not audited.
10. An ended request is held for 1 h, then dropped. Nothing is stored; a restart drops every
    request, and an answer to one sent before it is ignored. The tracker is part of the firmware
    service in `app/src/sensable/firmware.py` (Behavior 13), with `limits` and `keep_ended` as
    attributes tests set.
11. Each request: `id` (a random UUID), `device`, `action` (`check` or `update`), `status`
    (`pending`, `ok`, `error`, `unknown`), `created`, `deadline` (while pending, else null),
    `ended`, `error`, and for a check `update_available`. `GET /firmware/requests` lists every
    held request for the admin role only, newest first, leaving out hidden and gone devices.
    Every change publishes a `firmware-request` event carrying the request without `error`.
12. For an admin, the web reads `GET /firmware/requests` on load, when the stream first opens,
    and on every reconnect, and applies `firmware-request` events as they arrive, by the rules
    of maintenance-tracking.md's Behavior 14: one copy per `id`, an ended copy over a pending
    one, then one with `error` text over one without, else the newer; a read keeps what it
    lists and what the page changed, by event or `POST` answer, while it was in flight
    ([reads-and-live-events.md](reads-and-live-events.md)); an event that ends a request as
    `error` makes the web read the list again for the text. Nobody else reads it.

### Status

13. One firmware service in the app's services holds the tracker and each device's status. It
    computes a device's status with its transport's `firmware(device)`, for a device whose transport
    is enabled and has `firmware`, and holds None for any other. While a status is `updating` and
    lacks `installed` or `available`, it keeps the held status's value for each. The alert engine
    reads the held statuses through a function set on it once the service exists, as `ingest.remote`
    is set after the services are built; until then it reads None for every device. The service
    computes every device's status once the transports are built at start, then has the alert engine
    settle `firmware-update` (Behavior 16). After each report that is not a republish, for a device
    whose transport has `firmware`, ingest has it compute the device's status; when the status
    differs from the held one it replaces it, publishes a `firmware` event, `{"device": <id>,
    "firmware": <status or null>}`, and hands the status to the alert engine.
14. `DeviceOut` gains `firmware`, the held status or null, which every role sees.

### The alert

15. A built-in alert, ID `firmware-update`, kind `firmware`, title "Firmware update available",
    after `offline`, `stale` and `battery-low` wherever they are listed in that order.
    `AlertSettings` gains `firmware_update` with `on` (default false) and `severity` (default
    `info`), as a field with that default, so stored settings without it read the defaults.
    `AlertSettingsIn` (`PATCH /alerts/settings`) takes it as it takes `offline`, and `GET
    /alerts/settings` answers it. The file's `alerts.defaults` gains `firmware_update: false`, which
    sets `on`, with severity `info`; `_file_settings` and the alerts switch's import (`plan_import`)
    carry it. `BUILTIN_RULE_IDS` in `config.py` gains `firmware-update`; `Kind` in `alerts.py`,
    `DeviceAlertRuleOut.kind` in the API's schemas and `DeviceAlertRule.kind` in the web's types
    gain `firmware`; and every place that names the built-ins (`reload`'s built-in rules and
    `_site_on` in `alerts.py`, `rescope`'s built-in branch, `_listed`, `device_view` and
    `_check_override` in `alert_config.py`, and `render` in `push.py`) treats it as one. The alert
    settings in the Administration page (`AlertsAdmin.svelte`) gain a "Firmware update available"
    group with On and Severity, after Battery low.
16. It behaves as `offline` does in every respect but what raises it and its reminders: the same
    per-device override of `on` and `severity`, the same gates (a hidden or unplaced device, a
    device with its alerts off, a removed device raise nothing, and an alert they cover ends as
    `offline`'s does). It sends no reminders: it notifies once when it fires, whatever the site's
    `repeat`, and once acknowledged it sends nothing more, not even when the acknowledgement's time
    runs out, where other alerts send one reminder (owner, 2026-12-09). The device's status pill
    (Behavior 22) keeps showing the update. While on for a device, it fires when the device's held
    status turns `available` and resolves when it is anything else or None. Every rescope, as
    `offline` is raised by Behavior 7 of [alerts-per-device.md](alerts-per-device.md) (turning it on
    for the site or a device, turning a device's alerts back on, unhiding a device), fires it for
    each device whose held status is `available` then and whose alert is not firing. The settling at
    start (Behavior 13) does the same and also resolves each alert firing for a device whose held
    status is not `available`, since the status may have changed while Sensable was down; an alert
    already firing for an `available` device is left alone, so a restart does not notify again. Its
    value is null.
17. A device's override of it is offered only for a device whose transport has `firmware`; for
    any other, `PUT` of the override answers 409 "This device's transport has no firmware
    updates". `GET /devices/{id}/alerts` lists it after `battery-low` for such a device.
    `GET /alert-rules` lists it while on, and the push mute list offers it as it does the other
    built-ins.
18. Its push notification reads "<label> (<location>): a firmware update is available." and,
    resolved, "<label> (<location>): no firmware update is waiting now.", leaving out "(<location>)"
    as `render` does for the other built-ins. The versions are on the device page. The Alerts page
    names it by its title, as it names the others.

### The flag

19. `features.firmware`, default false, beside `control`, `pairing` and `metrics`: in
    `config/sensable.yaml`'s `features` and, after the features switch, in the database. A stored
    features value or import audit entry without `firmware` reads it as false. `FeaturesValues`
    (so `GET /features`) and `FeaturesIn` (`PATCH /features`) gain `firmware`, and `GET /site`'s
    `features` gains `firmware`, which the web reads for Behavior 21. The Features section of the
    Administration page shows its switch, "Firmware updates", only while an enabled transport has
    `firmware`.

### The controls

20. The device page gains a Firmware section for a device whose transport is enabled and has
    `firmware`. With a status, every role sees the installed and available versions, the state in
    words ("Up to date", "Update available", "Update scheduled", "Updating: 37%, about 4 min left"),
    the release notes as plain text, and the source as a link only when it starts with `https://`,
    else as text. With none, it reads "This device has reported no firmware information." The
    section is left out for a non-admin when the device has no status. The web applies each
    `firmware` event to the device it names, so this section changes without a reload, and a
    device read in flight keeps it (reads-and-live-events.md, Behavior 6).
21. For admins with `features.firmware` on, it holds "Check for update", and "Update firmware" while
    the status is `available`. "Update firmware" opens a confirmation dialog, leaving out "from
    <installed>" or "to <available>" where the version is null: "Update the firmware of <label> from
    <installed> to <available>? It can take up to 100 minutes. A battery device must be woken just
    before. If the update fails, the device may need to be reflashed by hand." with "Update" and
    "Cancel", focus on "Cancel" when it opens; on "Cancel", focus goes back to "Update firmware",
    and on "Update", whose button is then disabled, to the status line, which takes `tabindex="-1"`
    for it; and where "Update firmware" is disabled or gone when the dialog closes, to the status
    line too. Both buttons are disabled while a `POST` runs or a request for the device is pending.
    A status line (`role="status"`) announces the latest held request for the device: "Checking for
    an update…", "Updating firmware…", "Check: update available", "Check: no update", for a check
    that ended `ok` with `update_available` null "Check finished", "Update finished", "Failed" while
    the error text is being read, then "Failed: <error>", for a check that ended `unknown` "No
    answer: the device may be asleep. Wake it and try again.", and for an update that ended
    `unknown` "No answer within 3 hours: see the status above." A failed `POST` shows the API's
    detail in an alert (`role="alert"`). Every text is text, never markup.
22. A status pill (`badge info`), shown to every role, reads "Update available", "Update scheduled"
    or "Updating 37%" (without the figure while `progress` is null) for a device whose status is
    `available`, `scheduled` or `updating`, and nothing for `current` or no status (owner,
    2026-12-09). It sits in the device page's header beside the Online or Offline pill, and on the
    device's card (`DeviceCard.svelte`, on the Devices page, the Dashboard and location pages)
    beside the card's other pill. It follows each `firmware` event without a reload. On the
    device page, where the Firmware section is shown, the pill is a link to that section (`#fw`),
    not underlined, which the browser follows on the same page, leaving the section's heading clear of the sticky
    top bar at every width; on the card it stays plain text, since the card is itself a link to
    the device page (owner, 2026-12-09).

### The simulator

23. The simulator gives each simulated device of a model with `supports_ota` an `update` in its
    state: the plug (`3RSP02028BZ`) `available`, `installed_version` 1 and `latest_version` 2;
    every other such device `idle` with `installed_version` 1. It answers `ota_update/check`
    with `update_available` from that. It answers `ota_update/update` for an online device in a
    task of its own, so other requests are not held up: it publishes `updating` with `progress`
    in steps over `update_s` (default 6 s), then `idle` with the new version, then the answer
    `{"id": <id>, "from": ..., "to": ...}`. An offline device answers `Device didn't respond to
    OTA request`; an unknown `id`, `Device '<id>' does not exist`.

## Scope

### In scope

Acceptance criteria:

1. Behaviors 1 to 3: the contract; the `bench` transport implements it and drives the core's
   tests; `.github/kind-removal` passes.
2. Behavior 4: Zigbee2MQTT's mapping, from the captured payload and from each documented state, with
   every field of a wrong type (a boolean or a non-finite number included) read as null and long
   text cut.
3. Behavior 5: the two topics, with exactly `id` and `transaction`.
4. Behavior 6: the ACL grant, in `test_setup.py`'s whole-grant test, renamed from
   `test_app_acl_allows_only_commands_and_five_bridge_requests` for seven.
5. Behavior 7: each refusal, with its status and text, and nothing published or audited.
6. Behaviors 8 and 9: the audit entry before the publish, 503 with nothing recorded, and each
   way a request ends.
7. Behaviors 10 to 12: holding, dropping, the list, its event, and the web's merging rules.
8. Behaviors 13 and 14: the status, the versions kept while `updating`, the `firmware` event only
   on a change, `DeviceOut.firmware`, and the status and the alert after a restart.
9. Behaviors 15 to 18: the alert's settings, defaults, file value and import, the Administration
   page's group, override and its refusal, firing, resolving, each gate, each rescope's raise, the
   settling at start (it fires for an `available` device whose alert is not firing, resolves one
   firing for a device no longer `available`, and does not notify again for one already firing), the
   push text, and no reminder however long it fires or once its acknowledgement runs out, on SQLite
   and TimescaleDB.
10. Behavior 19: the flag, its default, a stored value without it, and the switch's visibility.
11. Behaviors 20 to 22: the device page's section with and without a status, by role, the controls,
    the confirmation and its focus, each status line, the status pill on the device page and the
    card for each state, and the device page's pill as a link to the section only where the
    section is shown, in vitest with jsdom.
12. Behavior 23, and one e2e test: an admin turns the flag on, checks and updates the simulated
    plug from its page and sees the progress and "Update finished"; a viewer sees the status
    and no controls, and follows the header pill to the section, whose heading ends up below the
    top bar at a desktop's and a phone's width.
13. `CHANGELOG.md` under *Unreleased*, with the upgrade step `./sensable build` then `./sensable up`
    so the broker allows the two new requests; `docs/api/openapi.json` and
    `config/sensable.schema.json` regenerated; `config/sensable.example.yaml`'s alert defaults and
    features; `docs/architecture.md`'s ACL baseline, its data-flow diagram's bridge requests and
    section 3's list of them, and section 6's built-in alerts; the `events` route's description of
    the live events; `transports.md`'s tables; the specs this amends (the header); a new core
    storage test file joining the TimescaleDB list in `AGENTS.md` and `.github/local-suite`.
14. The Threat model's refusals, each with its own test.

### Out of scope

* Scheduling an update for a sleeping device's next check (`ota_update/schedule`,
  `unschedule`): Sensable shows `scheduled` when the Zigbee2MQTT frontend set it.
* Aborting a running update (`ota_update/update/abort`), and downgrades (`check/downgrade`,
  `update/downgrade`, `schedule/downgrade`).
* A supplied image: `url`, `hex` or OTA parameters in any request (ADR-0031, Decided).
* Updating several devices in one action.
* Any transport but Zigbee2MQTT implementing `firmware`.
* Changing Zigbee2MQTT's own OTA settings (`ota.update_check_interval`,
  `disable_automatic_update_check`, the index location).
* Restoring reporting intervals that Zigbee2MQTT's reconfigure after an update resets.

### Deferred

None.

### Assumptions

* An answer's `error` text is cut to 2000 characters, as release notes are, and logged quoted so a
  newline in it cannot start a log line of its own (gate finding, whole change).
* The update limit is 3 h: Zigbee2MQTT documents 10 to 100 minutes, and an answer after 3 h is
  ignored, its outcome then visible only in the status.
* An ended request is held 1 h, longer than maintenance's 5 min, because an update ends long
  after the admin started it.
* The alert sends no reminders (owner, 2026-12-09): a waiting update is not urgent, and repeated
  notices would get it muted; the status pill carries it after it is acknowledged.
* The alert fires on `available` only: `scheduled` means an admin already acted, and `updating`
  is already underway.
* Release notes and source are cut to 2000 characters, enough for the captured notes many times
  over; versions to 64.
* Turning `features.firmware` on asks for no confirmation, as Pairing does: each update is
  confirmed on its own.
* The request event is `firmware-request`, hyphenated as `remote-setting` and `alert-ack` are.
* Versions are strings in the neutral shape, since Zigbee2MQTT gives numbers and other
  transports may give dotted versions.
* Not checked: whether Zigbee2MQTT clears a device's `updating` state after it restarts
  mid-update. If it does not, the status stays `updating` until the device next reports one,
  and a check, which no status refuses, is the way to ask again.
* Not checked: whether Zigbee2MQTT's progress messages keep `installed_version` and
  `latest_version`; Behavior 13 keeps the last known values if they do not.
* The pill's link is named by the pill's own text, with nothing added: it sits in the header
  beside the device's name (Behavior 22).
* The pill links only where the Firmware section is shown (`app.can(device, 'firmware')`); a
  firmware status from a transport without the capability leaves it plain (Behavior 22).

## Threat model

What crosses the boundary, and who controls it:

* API requests to the three routes, from users signed in through Pomerium.
* The device's `update` state, published by Zigbee2MQTT, whose `latest_release_notes` and
  `latest_source` come from the Koenkk/zigbee-OTA index and its manufacturers' release notes.
  Any client with write access to `<base>/#` could publish one.
* Zigbee2MQTT's answers on `bridge/response/device/ota_update/...`, whose `error` text echoes
  its own and the device's messages.
* The firmware image itself, which Zigbee2MQTT fetches and installs. Sensable never handles it;
  what it controls is whether and for which device an update is asked for.

What must be refused, each with its own test:

1. A viewer or operator calling either `POST`: 403, nothing published, nothing audited.
2. Either `POST` with `features.firmware` off: 403, nothing published.
3. Either `POST` without the CSRF header: 403, via the existing middleware.
4. A device unknown or hidden: 404; one whose transport lacks `firmware` or does not list it:
   409; nothing published, nothing audited.
5. An update for a device whose status is not `available`, `updating` included: 409, nothing
   published.
6. A request body with any field: it is ignored, and the published payload holds only `id` and
   `transaction`, so no `url`, `hex` or OTA parameter reaches Zigbee2MQTT from Sensable.
7. A publish by the `sensable` MQTT user to any `bridge/request/` topic other than the seven
   granted: the generated ACL does not allow it (`test_setup.py`'s whole-grant test).
8. An answer with another request's `transaction`: ignored.
9. Release notes, source, versions or an error rendered as markup: `web/src` uses no `{@html`
   and no `innerHTML` (`test_web_renders_no_markup_from_strings` in the Zigbee2MQTT transport's
   `test_rename.py` already scans all of `web/src`), and a `source` not starting with
   `https://` is never a link.
10. An `update` state whose fields have the wrong type, a boolean or a non-finite number among them,
    or text past its limit: read as null, or cut (criterion 2).
11. `GET /firmware/requests` for a viewer, an operator or no one signed in: 403 or 401, as the
    other admin reads answer.
12. A request's `error` text on the `firmware-request` event: left out, so it reaches only an
    admin's read of the list.

The local suite already runs secret scanning (gitleaks), `npm audit` and `pip-audit`.
