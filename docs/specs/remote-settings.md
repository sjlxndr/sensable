# Spec: device control changes settings on remote devices

Status: implemented (PR #188).

## Requirement

The owner, 2026-12-06: "enables controlling/changing settings on remote devices. My intent is
that this should work for zigbee but also be generic/indirected enough that it could work with
other types of devices (LoRA for example)." First asked as a new feature under **Admin →
Features**, then amended the same day: "The request I made should actually amend the existing
device control feature, not make a separate feature."

## Audience

Whoever reviews this change, and later whoever adds a second transport (LoRa or another radio)
and needs to know what it must provide. It says which device settings zbui changes, how a
change is tracked until the device has it, and the interface between device control and a
transport.

## Constraints that pull against each other

* **Generic against what zbui has.** Every device zbui knows today comes through
  Zigbee2MQTT: ingest, the catalog (`PropertySpec` in `app/src/zbui/catalog.py`), the registry's
  `Device` and commands are Zigbee2MQTT-shaped. Resolved (Decided): only changing settings goes
  behind a transport interface. The interface takes a registry `Device`, so a second radio needs
  its devices built as `Device`s, through ingest of its own, before it can implement it
  (ADR-0026, Consequences).
* **Sent against applied.** A Zigbee2MQTT `set` has no acknowledgement
  ([ADR-0023](../adr/0023-track-what-zbui-asked-for.md)): zbui learns a value took only when a
  state message carries it, which with Zigbee2MQTT's `optimistic` on (the default) may be its
  assumed value rather than the device's report. A sleeping Zigbee device may not hear a write
  for an hour, and a LoRaWAN class A device takes a downlink only after its next uplink.
  Command tracking holds an intent in memory for seconds, which neither survives. Resolved
  (Decided): a settings change is stored, sent again when the device next reports, and ends
  applied, replaced, cancelled, failed or not confirmed.
* **Kept across a restart against acting late.** ADR-0023 keeps command intents in memory only,
  so a stale command is not sent hours later. Resolved: for settings, the owner's choice
  (Decided) stores them, which amends ADR-0023 for settings only. A setting is a configuration
  value, not a state a person at the device changes, and the 24 h limit bounds how late one can
  land.
* **Two ways to write a setting.** With `features.control` on, `POST /devices/{id}/commands` writes
  any writable property today, including Zigbee2MQTT's `config` ones, tracked as a command
  (`app/tests/test_commands.py` sends `led_brightness`, a `config` property of the test fixture's
  plug). Two paths for one setting would track it two ways. Resolved: the commands route refuses a
  property a transport lists as a setting (Behavior 7), which amends
  [command-tracking.md](command-tracking.md). Its tests in `app/tests/test_commands.py`, and
  `test_control_enabled`'s out-of-range check in `app/tests/test_api.py`, use a copy of the fixture
  in which `led_brightness` has no category, so it stays a writable number that is not a setting.
* **Who sees a request.** Every signed-in client reads requests and their events, but who made
  one is an operator's email. Resolved: as for command intents (ADR-0023), a request carries no
  actor; the audit row written with it keeps who.
* **Names.** "Device settings" already means zbui's own per-device settings (hidden,
  stale-after, panels: [device-settings.md](device-settings.md)), at `/devices/{id}/settings`,
  shown to admins under a **Settings** heading (`DeviceSettings.svelte`). Resolved: these are
  **remote settings** in the API (`/devices/{id}/remote-settings`), and the device page's
  section is headed **Settings on the device**.

## Behavior

1. **Part of device control.** Changing a remote setting needs `features.control` on and the
   operator role, as sending a command does
   ([ADR-0010](../adr/0010-device-control-feature-flag.md),
   [features-switch.md](features-switch.md)). No feature key is added. **Admin → Features**
   describes control as "Operators can switch writable devices and change their settings", and
   its confirmation says the same.
2. **What a setting is.** A transport lists, for each device it handles, the settings it can
   write and see reported. For Zigbee2MQTT these are the device's exposes with `category:
   "config"` and both the state and set bits in `access` (1 and 2), of type numeric, enum, or
   binary with both `value_on` and `value_off`. A set-only expose (no state bit) is not listed,
   since no report could confirm it, nor is a text, list or composite one. Each setting is
   described in a transport-neutral shape: `key`, `label`, `type` (`number`, `boolean` or
   `choice`), and as the type needs `min`, `max`, `step`, `unit`, `choices`, plus
   `description` and the device's last reported `value` (null when none). A `boolean`'s value
   is true for a report of `value_on`, false for `value_off`, and null for anything else.
3. **The transport interface.** `app/src/zbui/remote/` holds the interface and a list of
   transports; a device's transport is the first whose `handles` is true. A transport
   provides:
   * `handles(device)`: whether it writes this device's settings (for Zigbee2MQTT, a device in
     its device list);
   * `settings(device)`: the list in Behavior 2;
   * `write(device, key, value)`: sends the value, addressing the device by its current name;
     raises when it cannot be sent now (for Zigbee2MQTT, MQTT is down);
   * `confirms(device, key, value, report)`: whether a state report from the device carries
     the value. For Zigbee2MQTT: a `boolean` when the payload's key equals the expose's
     `value_on` for true or `value_off` for false; a `choice` when it equals the value; a
     `number` when it is less than half a `step` from the value, or, when there is no step,
     within a millionth of the value (of 1 for a value smaller than 1).

   Core code validates a value against the setting's description before any write: a `boolean` takes
   JSON true or false, a `choice` one of its `choices`, and a `number` a finite JSON number that is
   not a boolean, within `min` and `max`, and, when `step` is set, within a millionth of a step of a
   whole number of steps from `min` (from 0 when there is no `min`). The Zigbee2MQTT transport sends
   a boolean as `value_on` or `value_off`. Only the Zigbee2MQTT transport is built.
4. **A change is a request.** `PUT /devices/{id}/remote-settings/{key}` with `{"value": ...}` first
   stores the request (a new id, device, key, value, status `pending`, made at, sends 0) with an
   audit row (`remote_setting.set`, by the operator, target the device, detail the key and value) in
   one transaction, then sends it through the transport and counts the send. A device holds one
   request per key: a new one replaces a pending one, which ends `replaced`. If the send raises, the
   request ends `failed` and the route answers 503; otherwise it answers 202 with the request.
   Stored before the send, a report that arrives before the route returns still finds it.
5. **Tracking.** The engine sees every state message for the device before ingest drops a
   republish (`Ingest._state`, as `CommandTracker.observe` does), and every `availability`
   message:
   * a state message whose report the transport `confirms` ends the request `applied`,
     republish or not;
   * a state message that is not a republish (`is_republish`), or `availability` changing to
     `online` from another state, means the device is awake: a request not confirmed by it is
     sent again when it has been sent before and its last send is at least
     `remote_resend_after` old (60 s by default), so a chatty device is not flooded. A request
     sent `remote_max_sends` times (10 by default) is not sent again and waits for the limit. A
     send that raises is not counted and leaves the last send as it was, so the request stays
     pending for the next report. Resends run in the background, so a slow publish does not
     hold up ingest. A resend for a key the transport no longer lists for the device (after a
     re-interview or a firmware change) ends the request `cancelled`. Nothing is resent while
     device control is off.

   A sweep, run each minute and callable on its own by tests, ends `not_confirmed` every request
   pending longer than `remote_limit` (24 h by default), and `cancelled` every request whose device
   no transport handles any longer (for Zigbee2MQTT, one that has left its device list:
   `Device.in_catalog` false). The three are `Settings` fields, `ZBUI_REMOTE_RESEND_AFTER`,
   `ZBUI_REMOTE_MAX_SENDS` and `ZBUI_REMOTE_LIMIT`, passed through from `.env` as the command ones
   are (`PASS_THROUGH` in `app/src/zbui/setup.py`). Pending requests are stored, so a restart keeps
   them and their limits; one stored but never sent (the process stopped between the two) ends
   `failed` at start. Device control off ends every pending request `cancelled`:
   `Features.update` turning `control` off cancels them, and so does a start with control off (the
   only way control turns off while it comes from `config/zbui.yaml`). Each change of a request
   publishes a `remote-setting` event with the request.
6. **Storage.** A migration adds `remote_settings`: one row per device and key, holding its
   latest request (id, value, status, made at, sends, last sent, ended at). A new request
   overwrites the row, so a replaced request is seen only in its `remote-setting` event.
7. **What the routes answer.** `GET /devices/{id}/remote-settings` (any signed-in user) answers the
   device's settings (Behavior 2), each with its request if it has one; with no transport handling
   the device, the list is empty. A request as answered or published holds id, device, key, value,
   status, made at, sends and ended at, and no actor. A `PUT` is refused with 403 when control is
   off or the user is not an operator, 404 for a device zbui does not know or hides (as every device
   route does) or, new to this route, one no transport handles, and 404 for a key it does not list,
   422 for a value its description refuses (Behavior 3), and answers 503 when it could not be sent
   (Behavior 4). `POST /devices/{id}/commands` refuses a property a transport lists as a setting of
   the device, with 422 naming the remote-settings route. The `GET /events` route description lists
   `remote-setting`.
8. **The device page.** The listed settings (Behavior 2) leave the **Current values** list for a
   **Settings on the device** section placed after it; a `config` property that is not listed
   (read-only, or of another type) stays in Current values. With control on, an operator gets a
   control per setting for its type (a number field with its unit, range and step, a checkbox, or a
   select), a Save button, and a status line for the setting's latest request: "Waiting for the
   device" while pending, "Applied", "Not confirmed", "Cancelled" or "Could not be sent", each with
   when; of two requests for one setting, the page keeps the one made later. "Applied" means a state
   message carried the value, which may be Zigbee2MQTT's assumed state (ADR-0023); the page does not
   say the device confirmed it. Anyone else sees each setting's value read-only. The page reads the
   list on load and follows `remote-setting` events, and reads it again when the event stream
   reconnects, which clears a choice not yet saved; a new copy of the device from a read of the
   device list does neither (#230). It meets WCAG 2.2 AA: each control is labeled, a status
   change is announced in a status region, and focus stays on the Save button used.
9. **The simulator.** `on_set` in `simulator/src/zbsim/__main__.py` applies a set to any
   writable `config` property its device model lists, and `step` in `simulator/src/zbsim/sim.py`
   stops overwriting those properties each tick, so a running stack shows a setting applied.

## Threat model

* **What crosses the boundary.** Values from an operator's browser, and reports from devices
  on the radio network (Zigbee today), which anyone in radio range with a joined device can
  shape.
* **What must be refused.**
  1. A write while control is off, or by a user who is not an operator (403), or without the
     CSRF header (the existing check).
  2. A device no transport handles, a key the device's transport does not list, and a value
     its description refuses: a boolean or non-finite number for a `number`, one off its range
     or step, a value not among a `choice`'s choices, anything but true or false for a
     `boolean` (404, 422). Nothing is stored or sent for any of them.
  3. A setting written through the commands route (422), so it is always tracked and audited as
     a request.
* **What a device can do.** A report can end a pending request as applied, or prompt a resend at
  most once per `remote_resend_after` and at most `remote_max_sends` sends in all; it cannot start a
  request or change its value. A forged report that falsely confirms a request leaves the device as
  it was, which its next real report shows.
* **What a client can see.** A request carries no actor (above).
* **Scanning.** The local suite runs gitleaks, `pip-audit` and `npm audit`
  (`.github/local-suite`), so the dependency and secret scanning check holds.

## Acceptance criteria

1. Settings listed for a Zigbee2MQTT device: exactly its `config` exposes with access bits 1 and
   2 of the listed types, in the neutral shape, with the last reported value (for a `boolean`,
   true, false, or null for a report that is neither `value_on` nor `value_off`); none for a
   device with none, and not a set-only or text one. `confirms` takes a number less than half a
   step away and not one half a step or more; validation takes a value on the step grid from 0
   when there is no `min`.
2. A `PUT` stores and audits before it publishes `<base>/<name>/set` with the expose's own
   value (for a boolean, `value_on` or `value_off`), answers 202 with a pending request with no
   actor, and publishes the `remote-setting` event; a failed send ends it `failed` with 503.
3. Tracking, with the limits set short in the tests: a matching report ends it applied, a republish
   included; a non-matching report resends only once `remote_resend_after` has passed since the last
   send, and a republish never resends; availability going online resends; the limit ends it not
   confirmed; a second request replaces the first; turning control off, or starting with it off,
   cancels it; a device leaving Zigbee2MQTT's list cancels it; a restart keeps it pending; a report
   while a request has not yet been sent does not send it; after `remote_max_sends` sends a report
   sends nothing; a resend that raises leaves it pending and uncounted; a resend after a rename uses
   the device's new name.
4. Each refusal in the Threat model, with nothing stored or sent, including 404 for a device
   that has left Zigbee2MQTT's list; 404 for an unknown or hidden device.
5. The device page: an operator with control on gets a labeled control per setting, Save, and
   the status line, announced, with focus kept on Save; a viewer, or anyone with control off,
   gets the read-only list; a non-listed `config` property stays in Current values. Component
   tests.
6. Criteria 1 to 5 are tests that fail before the change. `make lint`, `make test`, the
   TimescaleDB run, the web checks and `make e2e` pass. On a running stack with the simulator,
   an operator changes the simulated sensor's `temperature_units` and sees it applied.
7. `make openapi` regenerated; the three `Settings` fields in `PASS_THROUGH`, `.env.example`,
   [env-passthrough.md](env-passthrough.md) and `app/tests/test_setup.py`; CHANGELOG, README and
   `docs/architecture.md` describe it; **Admin → Features**, `Features.test.ts`, features-switch.md
   and the README describe control as including settings; `web/src/lib/state.svelte.ts` listens for
   `remote-setting`; the new storage test file joins the TimescaleDB lists in `.github/local-suite`
   and AGENTS.md, and `app/src/zbui/remote/` joins AGENTS.md's layout table; ADR-0010, ADR-0023 and
   command-tracking.md get "Amended by" lines.

## Out of scope

* A feature key of its own (owner, 2026-12-06).
* Zigbee2MQTT's own per-device options (`bridge/request/device/options`, such as `debounce`):
  they live on the bridge, not the device.
* Set-only settings (no state bit), and text, list and composite settings.
* Moving ingest, the catalog or commands behind transports, and any transport but
  Zigbee2MQTT.
* Keeping a setting in sync after it is applied (Decided).
* Changing a setting for several devices at once.

## Deferred

* Zigbee2MQTT's per-device options, as a second kind of setting a transport may list.
* Set-only settings, confirmed by a `/get` after the write where the expose has the get bit.

## Decided

* **Part of device control** (owner, 2026-12-06): changing settings amends the existing
  device control feature rather than adding a feature of its own.
* **Depth of indirection** (owner, 2026-12-06): changing settings, its routes and the device
  page speak only to a transport interface (list a device's settings, write one, recognize a
  report that confirms it). Zigbee2MQTT is its first implementation; another transport, such as
  LoRa, adds its own without changing the core. Ingest and the device catalog stay
  Zigbee2MQTT-specific; moving them behind transports is not part of this work.
* **What happens after a setting is sent** (owner, 2026-12-06): zbui stores the value asked
  for and shows it as pending; it sends it again whenever the device next reports anything,
  marks it applied once a report carries it, and shows it as not confirmed after a long limit,
  then stops. It does not keep a setting in sync after it is applied.

## Assumptions

* Operators change settings, as they send commands: both are device control.
* The limit is 24 h, the resend gap 60 s and the cap 10 sends. The cap bounds a device that reports
  the key with another value, refusing the write, which the owner's "whenever the device next
  reports" would otherwise resend to every minute for a day. The gap narrows "whenever the device
  next reports": a mains-powered device reports every few seconds, and resending at each report
  would flood it.
* A resend at a report assumes the device is still listening when it arrives. For a sleeping
  Zigbee device that zigbee-herdsman knows is sleepy, herdsman queues a failed send until the
  device next talks (ADR-0023); for one it does not, a resend lands only if the device is
  still awake.
* The API calls them remote settings, so they are not confused with zbui's own device settings.
* With control off, the device page still lists settings read-only, as it does today.
* A device keeps one request per key; the audit log holds the history.
