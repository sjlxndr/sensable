# Spec: device control changes settings on remote devices

Status: draft.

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
  Zigbee2MQTT: ingest, the catalog (`PropertySpec` in `app/src/zbui/catalog.py`) and commands
  are Zigbee2MQTT-shaped. Resolved (Decided): only changing settings goes behind a transport
  interface; ingest, the catalog and commands stay as they are.
* **Sent against applied.** A Zigbee2MQTT `set` has no acknowledgement
  ([ADR-0023](../adr/0023-track-what-zbui-asked-for.md)): zbui learns a value took only when a
  state message carries it. A sleeping Zigbee device may not hear a write for an hour, and a
  LoRaWAN class A device takes a downlink only after its next uplink. Command tracking keeps an
  intent in memory for seconds, which neither survives. Resolved (Decided): a settings change
  is stored, sent again when the device next reports, and ends applied, replaced, cancelled or
  not confirmed.
* **Two ways to write a setting.** With `features.control` on, `POST /devices/{id}/commands`
  already writes any writable property, including Zigbee2MQTT's `config` ones, tracked for
  seconds as a command. Two paths for one setting would track it two ways. Resolved: the
  commands route refuses a property a transport lists as a setting (Behavior 6).
* **Names.** "Device settings" already means zbui's own per-device settings (hidden,
  stale-after, panels: [device-settings.md](device-settings.md)), at
  `/devices/{id}/settings`. Resolved: these are **remote settings** in the API
  (`/devices/{id}/remote-settings`), and the device page's section is headed **Settings on the
  device**, apart from the admin's **Settings** block (`DeviceSettings.svelte`) that holds
  zbui's own.

## Behavior

1. **Part of device control.** Changing a remote setting needs `features.control` on and the
   operator role, as sending a command does ([ADR-0010](../adr/0010-device-control-feature-flag.md),
   [features-switch.md](features-switch.md)). No feature key is added. **Admin → Features**
   describes control as "Operators can switch writable devices and change their settings", and its
   confirmation says the same.
2. **What a setting is.** A transport lists, for each device it handles, the settings it can
   write. For Zigbee2MQTT these are the device's exposes with `category: "config"` and the set
   bit in `access`, of type numeric, binary or enum; a text, list or composite one is not
   listed. Each setting is described in a transport-neutral shape: `key`, `label`, `type`
   (`number`, `boolean` or `choice`), and as the type needs `min`, `max`, `step`, `unit`,
   `choices`, plus `description` and the device's last reported `value` (null when none).
3. **The transport interface.** A transport, in `app/src/zbui/remote/`, provides:
   * `handles(device)`: whether it writes this device's settings;
   * `settings(device)`: the list in Behavior 2;
   * `write(device, key, value)`: sends the value; raises when it cannot be sent now (for
     Zigbee2MQTT, MQTT is down);
   * `confirms(device, key, value, report)`: whether a report from the device carries the
     value (for Zigbee2MQTT, the payload's key equals it; for a number, within half its
     `step`, or equal when it has none).

   Core code validates a value against the setting's description before any write: a
   `boolean` takes true or false, a `choice` one of its `choices`, a `number` a number within
   `min` and `max`, and on `step` from `min` when both are set. The Zigbee2MQTT transport maps
   `boolean` to the expose's `value_on` and `value_off`. Only the Zigbee2MQTT transport is
   built; the interface is the whole contract another transport meets.
4. **A change is a request.** `PUT /devices/{id}/remote-settings/{key}` with `{"value": ...}`
   stores a request (device, key, value, who, when, status `pending`, sends 1, last sent),
   writes an audit row (`remote_setting.set`, target the device, detail the key and value) in
   the same transaction, sends it through the transport, and answers 202 with the request. A
   later request for the same device and key replaces a pending one (status `replaced`). A
   request that cannot be sent at all (the transport raises) is not stored, and the route
   answers 503.
5. **Tracking.** For each pending request of a device, every report from the device (a state
   message, or `availability` going online):
   * ends it `applied` when the transport confirms the value;
   * otherwise sends it again when its last send is at least 60 s old, counting the send.

   A request still pending 24 h after it was made ends `not_confirmed` and is not sent again.
   Pending requests are stored, so a restart keeps them and their 24 h limits. Turning device
   control off ends every pending request `cancelled`. Each change of a request publishes a
   `remote-setting` event with the request.
6. **What the routes answer.** `GET /devices/{id}/remote-settings` (any signed-in user)
   answers the device's settings (Behavior 2) and, for each, its latest request if there is
   one; with no transport handling the device, the list is empty. A `PUT` is refused with 403
   when control is off or the user is not an operator, 404 for a key the device does not list,
   and 422 for a value its description refuses (Behavior 3). `POST /devices/{id}/commands`
   refuses a property a transport lists as a setting of the device, with 422 naming the
   remote-settings route.
7. **The device page.** The settings rows the device page lists today, read-only among the readings,
   move to a **Settings on the device** section of their own, after **Control**. With control on, an
   operator gets a control per setting for its type (a number field with its unit and range, a
   checkbox, or a select), a Save button, and a status line: "Waiting for the device" while pending,
   "Applied", "Not confirmed after 24 h", "Replaced" or "Cancelled", each with when. Anyone else
   sees each setting's value read-only. The page follows `remote-setting` events. It meets WCAG 2.2
   AA: each control is labeled, a status change is announced, and focus stays on the Save button
   used.

## Threat model

* **What crosses the boundary.** Values from an operator's browser, and reports from devices
  on the radio network (Zigbee today), which anyone in radio range with a joined device can
  shape.
* **What must be refused.**
  1. A write while control is off, or by a user who is not an operator (403), or without the
     CSRF header (the existing check).
  2. A key the device's transport does not list, and a value its description refuses (404,
     422): nothing is sent or stored for either.
  3. A setting written through the commands route (422), so it is always tracked as a
     request and audited as one.
* **What a device can do.** A report can only end a pending request as applied, or prompt a
  resend at most once a minute; it cannot start a request or change its value. A forged report
  that falsely confirms a request leaves the device as it was, which its next real report
  shows.
* **Scanning.** The local suite runs gitleaks, `pip-audit` and `npm audit`
  (`.github/local-suite`), so the dependency and secret scanning check holds.

## Acceptance criteria

1. Settings listed for a Zigbee2MQTT device: exactly its writable `config` exposes of the three
   types, in the neutral shape, with the last reported value; none for a device with none.
2. A `PUT` stores, audits and publishes `<base>/<name>/set` with the expose's own value (for a
   boolean, `value_on` or `value_off`), and answers 202 with a pending request.
3. Tracking: a matching report ends it applied; a report that does not match resends it only
   once 60 s have passed since the last send; 24 h ends it not confirmed; a second request
   replaces the first; turning control off cancels it; a restart keeps it pending.
4. Each refusal in the Threat model, with nothing sent and nothing stored.
5. The device page: an operator with control on gets a control per setting and the status
   line; a viewer, or anyone with control off, gets the read-only list. Component tests.
6. Criteria 1 to 5 are tests that fail before the change; `make lint`, `make test`, the
   TimescaleDB run, the web checks and `make e2e` pass; on a running stack with the simulator,
   an operator changes a setting and sees it applied.
7. CHANGELOG, README and `docs/architecture.md` describe it; **Admin → Features** and the
   README describe control as including settings; the new storage test file joins the
   TimescaleDB lists in `.github/local-suite` and AGENTS.md;
   [ADR-0010](../adr/0010-device-control-feature-flag.md) gets an "Amended by" line.

## Out of scope

* A feature key of its own (owner, 2026-12-06).
* Zigbee2MQTT's own per-device options (`bridge/request/device/options`, such as
  `temperature_calibration` or `debounce`): they live on the bridge, not the device.
* Moving ingest, the catalog or commands behind transports, and any transport but
  Zigbee2MQTT.
* Keeping a setting in sync after it is applied (Decided).
* Text, list and composite settings.
* Changing a setting for several devices at once.

## Deferred

* Zigbee2MQTT's per-device options, as a second kind of setting a transport may list.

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
* The limit is 24 h and the resend gap 60 s.
* The API calls them remote settings, so they are not confused with zbui's own device settings.
* With control off, the device page still lists settings read-only, as it does today.
