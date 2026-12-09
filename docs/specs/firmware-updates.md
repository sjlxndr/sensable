# Spec: firmware updates through the transport contract

Status: draft. Implements [ADR-0031](../adr/0031-firmware-updates-as-a-transport-capability.md):
firmware updates as an optional transport capability with one update status shape, Zigbee2MQTT
first, behind a feature flag off by default, and a `firmware-update` alert off by default.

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
* **ADR-0031 says the transport reports the status "as events".** This spec has the transport
  compute it from the device's stored state instead (`firmware(device)`, below). Zigbee2MQTT
  already puts the status in the device's state, which Sensable stores and reloads at start
  (`last_state`), so the status survives a restart with no new storage. A transport whose status
  arrives on its own topic carries it in a `Report`, as any value is. ADR-0031's line is
  amended to say so.
* **ADR-0031 lists `failed` among the states.** Zigbee2MQTT documents four `update` states
  (`idle`, `available`, `scheduled`, `updating`) and none for a failure. A failure is the
  outcome of a request Sensable sent (Behavior 9), not a state of the device.
* **An update outlasts every request timeout.** Zigbee2MQTT answers `ota_update/update` once the
  update finishes, which its documentation puts at 10 to 100 minutes. Both routes answer 202 at
  once and the request is tracked in the background, as maintenance-tracking.md does for
  re-interview and reconfigure, with a limit long enough for an update.
* **A sleeping device does not answer.** Zigbee2MQTT's documentation says a battery device
  usually answers a check or an update only when woken right before it. The controls say so;
  Sensable does not schedule (Out of scope).
* **Zigbee2MQTT's request takes a firmware source.** `ota_update/update` accepts a `url` (an
  index, a firmware file or hex data) besides the device's `id`. ADR-0031 defers supplied
  images, so Sensable sends the `id` and nothing else (Threat model).
* **The flag covers acting, not reading.** The status and the alert read only what the device
  already reports, so they work with the flag off (ADR-0031, Decided).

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
   | `installed` | string or null | The version installed, as the transport gives it |
   | `available` | string or null | The version on offer, as the transport gives it |
   | `progress` | number 0 to 100, or null | While `updating` |
   | `remaining` | whole seconds, or null | While `updating`: the transport's estimate |
   | `notes` | string or null | The release notes of the version on offer |
   | `source` | string or null | Where the version on offer comes from |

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
   `zigbee2mqtt`, no for the others; its method table gains the three calls.

### Zigbee2MQTT

4. `firmware(device)` reads `device.state["update"]`. It answers None unless that is an object
   whose `state` is `idle` (read as `current`), `available`, `scheduled` or `updating`. Then:
   `installed` from `installed_version` and `available` from `latest_version`, each a string or
   number given as a string; `progress` from `progress` and `remaining` from `remaining`, each a
   finite number, kept only while `updating`, `progress` clamped to 0 to 100 and `remaining`
   rounded to whole seconds at 0 or more; `notes` from `latest_release_notes` and `source` from
   `latest_source`, each a string cut to 2000 characters. A field of any other type is null.
   A sensor's `update` as captured by the owner (2026-12-09):
   `{"installed_version":4101,"latest_version":4103,"state":"available","latest_release_notes":"1. Optimized power consumption...","latest_source":"https://raw.githubusercontent.com/Koenkk/zigbee-OTA/master/images/Sonoff/SN-TLSR8656-02B-01-v1.0.7.ota"}`.
5. `check` publishes `<base>/bridge/request/device/ota_update/check` and `update` publishes
   `<base>/bridge/request/device/ota_update/update`, each with the payload
   `{"id": <IEEE address>, "transaction": ...}` and no other key. The answer is matched by
   `transaction`, as `bridge_send` does. `ok` is `status == "ok"`; `error` is the answer's
   `error` when a string, else `request failed`; a check's `update_available` is
   `data.update_available` when a boolean, else null.
6. `./sensable setup` grants the `sensable` MQTT user write on exactly those two topics, beside
   the five it has, and no other `bridge/request/` topic. `docs/architecture.md`'s ACL baseline
   lists them.

### Requests

7. `POST /devices/{id}/firmware/check` and `POST /devices/{id}/firmware/update` refuse, in this
   order: without the admin role, 403; with `features.firmware` off, 403 "firmware updates are
   disabled (features.firmware)", as `require_pairing` answers; a device unknown or hidden, 404; a
   device whose transport is off or lacks `firmware`, 409 (`require_transport`); a device its
   transport does not list (`in_catalog` false), 409 "This device is not in its transport's device
   list"; for `update`, a device whose status is `updating`, 409 "This device is already updating",
   and one whose status is anything else but `available`, 409 "No update is available for this
   device: check first"; a device with a pending request of either kind, 409 "A firmware check or
   update of this device is still running: wait for it to finish". The last check reserves the
   device with no await before it, as maintenance-tracking.md's Behavior 1 does, and every exit that
   does not record the request releases it.
8. They then write one audit entry, action `device.firmware_check` or `device.firmware_update`,
   the device ID as target, detail `{}` for a check and `{"from": installed, "to": available}`
   for an update, before the publish; call the transport; and on success record the request as
   pending and answer 202 with it, with no await between the two. `RuntimeError` answers 503 and
   records nothing, the audit entry standing, as maintenance-tracking.md's Behavior 6 has it.
9. A request ends `ok` when the answer is `ok`, `error` with the answer's text when it is not,
   and `unknown` when its limit passes first: 600 s for a check, 3 h for an update. A later
   answer is ignored. Nothing is sent again. The outcome is logged, not audited.
10. An ended request is held for 1 h, then dropped. Nothing is stored; a restart drops every
    request, and an answer to one sent before it is ignored. One tracker lives in the app's
    services, in `app/src/sensable/firmware.py`, with `limits` and `keep_ended` as attributes
    tests set.
11. Each request: `id` (a random UUID), `device`, `action` (`check` or `update`), `status`
    (`pending`, `ok`, `error`, `unknown`), `created`, `deadline` (while pending, else null),
    `ended`, `error`, and for a check `update_available`. `GET /firmware/requests` lists every
    held request for the admin role, newest first, leaving out hidden and gone devices. Every
    change publishes a `firmware_request` event carrying the request without `error`.

### Status

12. `DeviceOut` gains `firmware`: the device's status, or null when its transport is off, lacks
    `firmware`, or `firmware(device)` answers None. Every role sees it.
13. After each report that is not a republish, for a device whose transport has `firmware`,
    ingest computes the status; when it differs from the last one computed for the device, it
    publishes a `firmware` event, `{"device": <id>, "firmware": <status or null>}`, and hands the
    status to the alert engine (Behavior 15). The last status is held in memory; at start it is
    computed from the stored state.

### The alert

14. A built-in alert, ID `firmware-update`, title "Firmware update available", beside `offline`,
    `stale` and `battery-low`. `AlertSettings` gains `firmware_update` with `on` (default false) and
    `severity` (default `info`), as a field with that default, so stored settings without it read
    the defaults; `AlertSettingsIn` (`PATCH /alerts/settings`) takes it as it takes `offline`, and
    `GET /alerts/settings` answers it. The file's `alerts.defaults` gains `firmware_update: false`,
    which sets `on`, with severity `info`. A device's override sets `on` and `severity`, as for
    `offline`; it is offered only for a device whose transport has `firmware`, and refused with 409
    for any other.
15. While it is on for a device, it fires when the device's status turns `available` and
    resolves when the status is anything else or null. Turning it on, for the site or for a
    device, and the rescope at start fire it for every device whose status is `available` then,
    as Behavior 7 of [alerts-per-device.md](alerts-per-device.md) does for `offline`. Reminders
    follow the site's `repeat`.
16. It appears wherever the other built-ins do: the alert settings in the Administration page,
    the device's alert settings, `GET /alert-rules` while on, and the push mute list.

### The flag

17. `features.firmware`, default false, beside `control`, `pairing` and `metrics`: in
    `config/sensable.yaml`'s `features` and, after the features switch, in the database. A stored
    features value or import audit entry without `firmware` reads it as false. `FeaturesValues` (so
    `GET /features`) and `FeaturesIn` (`PATCH /features`) gain `firmware`, and `GET /site`'s
    `features` gains `firmware`, which the web reads for Behavior 19. The Features section of the
    Administration page shows its switch, "Firmware updates", only while an enabled transport has
    `firmware`.

### The controls

18. The device page gains a Firmware section, for a device whose `firmware` is not null, shown
    to every role: the installed and available versions, the state in words ("Up to date",
    "Update available", "Update scheduled", "Updating: 37%, about 4 min left"), the release
    notes as plain text, and the source as a link only when it starts with `https://`, else as
    text.
19. For admins with `features.firmware` on, it holds "Check for update" and, while the state is
    `available`, "Update firmware", which asks first: "Update the firmware of <label> from
    <installed> to <available>? It can take up to 100 minutes. A battery device must be woken
    just before. If the update fails, the device may need to be reflashed by hand." Both are
    disabled while a request for the device is pending, with the pending request's action in a
    status line. An ended request shows its outcome there until it is dropped: "Check: update
    available", "Check: no update", "Update finished", "Failed: <error>" or "No answer: the
    device may be asleep. Wake it and try again." Errors are text, never markup.
20. The Devices page marks a device whose state is `available` or `updating` with
    "Update available" or "Updating" beside its name.

### The simulator

21. The simulator gives each simulated device an `update` in its state, `idle` with
    `installed_version` 1 by default, and `available` with `latest_version` 2 for one device.
    It answers `ota_update/check` with `update_available` from that, and `ota_update/update` for
    an online device by publishing `updating` with `progress` in steps over `update_s`
    (default 6 s), then `idle` with the new version, then the answer `{"id": <id>, "from": ...,
    "to": ...}`; an offline device answers `Device didn't respond to OTA request`. An unknown
    `id` answers `Device '<id>' does not exist`.

## Scope

### In scope

Acceptance criteria:

1. Behaviors 1 to 3: the contract, and a throwaway transport in `app/tests/transports/` that
   implements it drives the core's tests; `.github/kind-removal` passes.
2. Behavior 4: Zigbee2MQTT's mapping, from the captured payload and from each documented state,
   with every field of a wrong type read as null and long text cut.
3. Behavior 5: the two topics, with exactly `id` and `transaction`.
4. Behavior 6: the ACL grant, in `test_setup.py`'s whole-grant test, renamed from
   `test_app_acl_allows_only_commands_and_five_bridge_requests` for seven.
5. Behavior 7: each refusal, with its status, and nothing published or audited.
6. Behaviors 8 and 9: the audit entry before the publish, 503 with nothing recorded, and each
   way a request ends.
7. Behaviors 10 and 11: holding, dropping, the list and its event.
8. Behaviors 12 and 13: `DeviceOut.firmware`, the `firmware` event only on a change, and the
   status after a restart.
9. Behaviors 14 to 16: the alert's settings, defaults, override refusal, firing, resolving and
   the raise on turning it on and at start, on SQLite and TimescaleDB.
10. Behavior 17: the flag, its default, a stored value without it, and the switch's visibility.
11. Behaviors 18 to 20: the device page's section, controls, confirmation and outcomes, and the
    Devices page mark, in vitest with jsdom.
12. Behavior 21, and one e2e test: an admin turns the flag on, checks and updates the simulated
    device from its page and sees the progress and "Update finished"; a viewer sees the status
    and no controls.
13. `CHANGELOG.md` under *Unreleased*, `docs/api/openapi.json` and `config/sensable.schema.json`
    regenerated, `docs/architecture.md`'s ACL baseline, the `events` route's description of the live
    events, `transports.md`'s tables, and `features-switch.md` naming the new key.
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

* The update limit is 3 h: Zigbee2MQTT documents 10 to 100 minutes, and an answer after 3 h is
  ignored, its outcome then visible only in the status.
* An ended request is held 1 h, longer than maintenance's 5 min, because an update ends long
  after the admin started it.
* The alert fires on `available` only: `scheduled` means an admin already acted, and `updating`
  is already underway.
* Release notes and source are cut to 2000 characters, enough for the captured notes many times
  over.
* Versions are strings in the neutral shape, since Zigbee2MQTT gives numbers and other
  transports may give dotted versions.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the two routes, from users signed in through Pomerium.
* The device's `update` state, published by Zigbee2MQTT, whose `latest_release_notes` and
  `latest_source` come from the Koenkk/zigbee-OTA index and its manufacturers' release notes.
  Any client with write access to `<base>/#` could publish one.
* Zigbee2MQTT's answers on `bridge/response/device/ota_update/...`, whose `error` text echoes
  its own and the device's messages.
* The firmware image itself, which Zigbee2MQTT fetches and installs. Sensable never handles it;
  what it controls is whether and for which device an update is asked for.

What must be refused, each with its own test:

1. A viewer or operator calling either route: 403, nothing published, nothing audited.
2. Either route with `features.firmware` off: 403, nothing published.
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
9. Release notes, source or an error rendered as markup: `web/src` uses no `{@html` and no
   `innerHTML` (`test_web_renders_no_markup_from_strings` in the Zigbee2MQTT transport's
   `test_rename.py` already scans all of `web/src`), and a `source` not starting with
   `https://` is never a link.
10. An `update` state whose fields have the wrong type, or text past 2000 characters: read as
    null, or cut (criterion 2).

The local suite already runs secret scanning (gitleaks), `npm audit` and `pip-audit`.
