# Spec: re-interview and reconfigure a device from zbui

Status: draft. Phase 3 of [ADR-0022](../adr/0022-device-administration-from-the-zbui-ui.md),
which settled the functions (re-interview and reconfigure, nothing else) and that neither has a
feature flag (owner, 2026-12-03). Amends [ADR-0015](../adr/0015-pairing-from-the-zbui-ui.md),
whose Out of scope kept both in the Zigbee2MQTT frontend, and
[ADR-0007](../adr/0007-z2m-frontend-lan-only.md). Also closes
[#129](https://github.com/sjlxndr/zbui/issues/129): the CHANGELOG's pairing entry still names
**Settings → Pair devices**, which is now **Admin → Pair devices**.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and the
gate reviewer. Operators land here to learn what the two buttons do and when to use them.

## Constraints and where they conflict

* **Zigbee2MQTT answers only when the work is done, and the proxy will not wait for it.**
  Zigbee2MQTT 2.14.3 (the image `compose.yaml` pins) awaits the whole interview or configure
  before it publishes the response (`deviceInterview` in `lib/extension/bridge.ts`, which awaits
  `Device.reInterview`; the request handler in `lib/extension/configure.ts`, which awaits
  `configure`), and neither handler sets a timeout of its own: how long it waits on a device
  that does not answer is up to the Zigbee stack beneath it. Pomerium ends a request after its
  route timeout, 30 s by default, and zbui's generated routes set none for the API
  (`render_pomerium` in `app/src/zbui/setup.py` sets one only for `/api/v1/events`). zbui
  therefore stops waiting at 25 s and says the work may still be running (below), rather than
  raising the proxy's timeout for the whole API.
* **A re-interview looks like a join to the Pairing card.** Zigbee2MQTT publishes the same
  `device_interview` events (`started`, then `successful` or `failed`) for a re-interview as for
  a join, and zbui forwards each as a `pairing` event. `applyPairingEvent` in
  `web/src/lib/pairing.ts` adds an entry for any interview event, so a re-interviewed device would
  appear under "Joined since this page opened". The Pairing card changes to start an entry only
  on `device_joined` (below).
* **Reconfigure can answer success without doing anything.** Zigbee2MQTT's `configure` returns
  without running when the same device is already being configured, and the request still
  answers `ok`. zbui reports what Zigbee2MQTT answered.
* **ADR-0015 keeps both functions in the Zigbee2MQTT frontend.** This spec moves them, so
  ADR-0015 and ADR-0007 each gain an "Amended by" line, as ADR-0007 did for pairing. The
  Zigbee2MQTT frontend's exposure (ADR-0007's decision) does not change.

## Terms

* **Re-interview**: Zigbee2MQTT's `bridge/request/device/interview`. It asks the device what it
  is (model, vendor, endpoints) again, then picks its definition again. For a device that joined
  but whose interview failed or stopped partway, so zbui shows no model or no readings.
* **Reconfigure**: Zigbee2MQTT's `bridge/request/device/configure`. It runs the device
  definition's `configure` step again: the reporting setup and bindings to the coordinator that
  tell the device how often and on what change to report. For a device that stopped reporting,
  or reports too rarely, after a battery swap or a firmware change. Zigbee2MQTT refuses a device
  whose definition has no `configure` step.

## Behavior

### The API

Two routes, each needing the `admin` role and the CSRF header every `POST` needs, with no body:

* `POST /api/v1/devices/{device_id}/interview`
* `POST /api/v1/devices/{device_id}/configure`

Each:

1. Answers 404 when `device_id` is not in the registry or the device is hidden (`get_device`,
   as rename does), and 409 when the device is not in Zigbee2MQTT's device list (`in_catalog`
   false), publishing nothing in any of these cases. The coordinator is never in the registry
   (`Registry.apply_catalog` skips it), so it is refused as an unknown device.
2. Publishes `{"id": <IEEE address>, "transaction": ...}` to
   `<base>/bridge/request/device/interview` or `.../device/configure`, through
   `Ingest.bridge_request`, and waits for the matching response for at most 25 s
   (`MAINTENANCE_TIMEOUT` in `app/src/zbui/ingest.py`).
3. Answers 204 when Zigbee2MQTT answers `ok`.
4. Answers 502 with `Zigbee2MQTT: <its error>` when it answers `error`. Zigbee2MQTT's own text
   is passed through, for example `Interview of 'x' (0x...) failed: ...`, `Device 'x' cannot be
   configured` or `Failed to configure (...)`.
5. Answers 504 when no answer comes within 25 s, with: `Zigbee2MQTT did not answer within 25 s
   and may still be working on it. After upgrading zbui, run ./zbui build then ./zbui up so the
   broker allows the request.`
6. Answers 503 when MQTT is not connected, as the pairing routes do.
7. Writes one audit entry per attempt that reached Zigbee2MQTT: action `device.interview` or
   `device.configure`, the device's IEEE address as target, and `result` `ok`, `error` or
   `timeout`.

The two share `bridge_call` in `app/src/zbui/api/routes.py` with permit join and remove. It
gains a timeout and a timeout message as arguments; the existing callers keep
`request_timeout` and their message.

### The controls

A new component, `web/src/components/DeviceMaintenance.svelte`, shown to admins for a device in
Zigbee2MQTT's device list, in two places:

* on the device page, after Rename and before Device settings;
* in the Set up devices panel on the Administration page, after Rename. A device whose
  interview failed is one this panel exists for.

It holds:

* Two buttons, **Re-interview** and **Reconfigure**, in one row.
* One line of help: "Re-interview asks the device what it is again; use it when the model or
  readings are missing. Reconfigure resends how often it reports; use it when it stops
  reporting."
* For a device whose power source is `Battery`, a second line: "{label} runs on a battery and
  may be asleep: press its button just before you start."
* While a request runs, its button reads **Interviewing…** or **Reconfiguring…**, and both
  buttons are disabled.
* On success, a `role="status"` line: "Re-interviewed {label}." or "Reconfigured {label}."
* On failure, a `role="alert"` banner holding the API's detail, and focus stays on the button
  that was pressed. A new attempt clears the banner and the status line.

`{label}` is the device's label as the device list shows it, at the moment the request was sent.

### The Pairing card

`applyPairingEvent` starts an entry only on `device_joined`. A `device_interview` event for a
device not in the list leaves the list unchanged; one for a device in it updates it as today.
A `device_leave` already behaves this way.

### The simulator

The simulator answers both requests, as Zigbee2MQTT 2.14.3 does, inline in its message loop as
it answers a join:

* `device/interview`: an `id` that names no device answers `Device '<id>' does not exist`.
  Otherwise it publishes `device_interview` `started`. An offline device then gets
  `device_interview` `failed` and answers `Interview of '<name>' (<ieee>) failed: Error: device
  did not respond`. An online one waits `interview_s`, publishes `device_interview`
  `successful` with its definition, republishes `bridge/devices`, and answers `{"id": <id>}`.
* `device/configure`: an unknown `id` answers as above. An offline device answers `Failed to
  configure (device did not respond)`. An online one answers `{"id": <id>}`.

The error texts after each prefix are the simulator's own. Zigbee2MQTT's prefixes are quoted
from its source.

## Scope

### In scope

Acceptance criteria:

1. Each route answers 204 when Zigbee2MQTT answers `ok`, after publishing exactly
   `{"id": <IEEE address>, "transaction": <its own>}` on the right topic.
2. Each answers 502 with Zigbee2MQTT's error text, and 504 with the message above after
   `MAINTENANCE_TIMEOUT`, and 503 with MQTT down.
3. Each writes the audit entry above for `ok`, `error` and `timeout`.
4. The refusals in the Threat model, each with its own test.
5. Permit join and remove keep their timeout and timeout message.
6. `DeviceMaintenance.svelte` behaves as described: the busy labels, both buttons disabled
   while one runs, the status line, the alert with focus kept on the pressed button, the
   battery line only for a battery device. Tested in vitest.
7. The device page shows the controls to an admin for a device in Zigbee2MQTT's device list,
   and not to an operator or viewer, nor for a device out of the list. The Set up devices panel
   shows them.
8. `applyPairingEvent` ignores an interview event for a device not in the list, and still
   follows a join to its interview's result.
9. The simulator answers both requests as described, tested in `simulator/tests/test_sim.py`.
10. End to end: an admin re-interviews and reconfigures a device on its page, against the
    simulator, and sees each status line; then takes the device offline and sees the
    re-interview's error.
11. `docs/api/openapi.json` regenerated. ADR-0015 and ADR-0007 record the amendment, and
    ADR-0022 is accepted and links this spec. `docs/hardware-day.md` says when to use each
    button. The CHANGELOG has an Added line for the buttons, including the `./zbui build` then
    `./zbui up` upgrade step, and its pairing entry says **Admin → Pair devices** (#129).

### Out of scope

* OTA firmware, bindings, groups, and blocking a device on remove (ADR-0022, Decided).
* A feature flag for either function (ADR-0022, Decided).
* Showing an interview's progress beyond the button's busy label, or its result after a 504.
  The device list refreshes as usual when Zigbee2MQTT republishes `bridge/devices`.
* Raising Pomerium's route timeout.
* Refusing a second request for a device while one is running.

### Deferred

None yet.

### Assumptions

* Zigbee2MQTT accepts the IEEE address as `id` for both requests, as it does for
  `device/remove`, which zbui already sends that way: both resolve the id through the same
  `resolveEntity` as remove does.
* 25 s leaves enough room under Pomerium's 30 s for the app to answer before the proxy does. In
  proxy mode the host's own reverse proxy also has a timeout, which zbui does not set.
* No confirmation dialog: neither function changes what the device is called, where it is, or
  whether it stays on the network, and a re-run is the fix for a run that went wrong.
* The simulator answers inline, blocking its message loop for `interview_s`, as its join
  already does; the e2e run tolerates the 2 s.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the two routes, from users signed in through Pomerium.
* `bridge/response/device/interview` and `.../configure` payloads from Zigbee2MQTT, read over
  MQTT. Any client with write access to `<base>/#` could publish one. Their error text echoes
  the device's friendly name and the Zigbee stack's own message.
* What a device says about itself when interviewed again (model, vendor). This already crosses
  at every join. A re-interview only lets an admin ask for it again, so nothing new is refused
  here.

What must be refused, each with its own test:

1. A viewer or operator calling either route: 403, and nothing published.
2. Either `POST` without the CSRF header: 403, via the existing middleware.
3. A device id not in the registry, or a hidden device: 404, and nothing published.
4. A device not in Zigbee2MQTT's device list: 409, and nothing published.
5. A response with another request's `transaction`: ignored, so the route answers 504.
6. A publish by the `zbui` MQTT user to any `bridge/request/` topic other than `permit_join`,
   `device/remove`, `device/rename`, `device/interview` and `device/configure`: the generated
   ACL does not allow it (`test_setup.py` asserts the whole `zbui` grant).
7. Zigbee2MQTT's error text rendered as markup: `web/src` uses no `{@html` and no `innerHTML`.
   The existing source assertion in `app/tests/test_rename.py` covers the new component.

The local suite already runs secret scanning (gitleaks), `npm audit` and `pip-audit`.
