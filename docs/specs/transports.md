# Spec: Sensable, with radios as transport plug-ins

Status: proposed; phase 0 implemented (PR #206); phase 1 implemented (PR #207); phase 2a
implemented (PR #211); phase 2b implemented (PR #213), its override form follow-up implemented
(PR #224); phase 2c implemented (PR #225); phase 3a implemented (PR #360).

Amended by [reads-and-live-events.md](reads-and-live-events.md): a `/site` read keeps a transport
entry an event brought while the read was in flight.

Superseded in part by [version-from-checkout.md](version-from-checkout.md): the CLI no longer
reads `SENSABLE_VERSION` from `.env` (the "**The CLI** takes `SENSABLE_IMAGE` and
`SENSABLE_VERSION`" bullet and criterion 35 hold for `SENSABLE_IMAGE` only).

Amended by [pairing-push.md](pairing-push.md): a `PairingOpened` event, on which the core pushes
to admins.

Records [ADR-0028](../adr/0028-rename-to-sensable.md) (the rename),
[ADR-0029](../adr/0029-radios-as-transport-plug-ins.md) (transports as plug-ins) and
[ADR-0030](../adr/0030-namespaced-device-ids-and-layered-property-specs.md) (device IDs and
property specs). Builds on [remote-settings.md](remote-settings.md), whose `Transport` protocol
this spec widens, and [kind-add-ons.md](kind-add-ons.md), whose discovery it reuses.

## Requirements as stated by the owner

All decided by the owner on 2026-12-07.

* Rename zbui to Sensable, across the repo, CLI, images, config paths and the UI's default
  `app_name`. The owner is the only user, so no compatibility shims.
* Radios are in-app transport plug-ins found by discovery, like panel kinds. A transport
  provides MQTT subscriptions and a parser that yields neutral events (device seen, reading,
  availability); catalog information (device info, property specs); commands and settings writes;
  capability flags.
* Transports in scope: Zigbee2MQTT, generic JSON over MQTT (a documented schema for DIY
  ESP-NOW, ESPHome and Tasmota gateways), ChirpStack, The Things Network (TTN). There is no
  LoRaWAN hardware yet: ChirpStack and TTN are built against documented payloads, fixtures and
  the simulator, and labeled experimental until tested.
* One MQTT broker connection per transport, with its own URL and credentials. Zigbee2MQTT and
  generic use the bundled Mosquitto.
* Zigbee2MQTT and the coordinator become optional: a Compose profile per transport, and `up`
  validates only the enabled transports. Zigbee2MQTT-only admin features (raw messages, the
  Zigbee2MQTT route, bridge maintenance) move under it.
* Namespaced device IDs, such as `zigbee:<ieee>` and `lora:<DevEUI>`. A simple migration; no
  careful upgrade path.
* Keep the `PropertySpec` / `exposes` shape, renamed neutrally.
* Property specs resolved in layers, the most specific winning: admin override in the UI, then
  a per-model profile (later; matching TTN brand and model, or ChirpStack device profile name),
  then the device's self-description (Zigbee2MQTT `exposes`; an optional meta message in the
  generic schema), then inference (`infer_spec`). The first version ships override,
  self-description and inference; profiles are deferred.
* Pairing stays Zigbee-only; other devices appear on their first report.
* Commands on delayed-write transports (LoRaWAN class A) are queued like settings: stored,
  pending, confirmed by a later report, expiring after a limit.
* Implementation order: namespaced IDs and migration, then Zigbee2MQTT behind the interface with
  no behavior change, then the generic JSON transport and simulator, then ChirpStack, then TTN.

## Audience

* **Whoever implements each phase**, who takes the behavior and the acceptance criteria for that
  phase from here, one pull request per phase, except phase 2, which is three (2a, 2b, 2c),
  and phase 3, which is two (3a, 3b).
* **Whoever writes a later transport**, who reads [The transport contract](#the-transport-contract)
  as the complete list of what a radio must provide.
* **The gate reviewer**, for the spec gate now and each phase's gate later.
* **The owner**, who runs each phase's cutover steps once on the only install (phases 0, 1
  and 2; the [rename's](#phase-0-the-rename) are the longest).

## Where the stated constraints conflict, and how this spec settles each

1. **The implementation order does not place the rename.** The rename touches nearly every file,
   so code written before it is written twice. It runs first, as phase 0, before the namespaced
   IDs (an assumption; see Assumptions).
2. **"Raw messages" moves under Zigbee2MQTT, but every transport's payloads are stored.** The
   `messages` table holds the raw payload of each state message, whatever the radio, and the
   device page's **Show raw messages** reads it through `GET /api/v1/devices/{id}/messages`.
   This spec follows the owner: the view is a capability, `raw_messages`, that Zigbee2MQTT
   declares and the other transports in scope do not; storing raw payloads, and pruning them,
   stays in the core for every transport. If the owner wants the view on every transport, the
   change is to declare the flag on the others, nothing more.
3. **LoRaWAN commands are in scope, but LoRaWAN devices describe nothing about themselves, and
   profiles are deferred.** A property is writable only if some layer says so, and without a
   profile only the admin override is left. The override therefore carries `settable`, and an
   admin who marks a LoRaWAN property settable gets commands (or, with `category: config`,
   settings) for it. Device control still gates every write.
4. **"Queued like settings" meets ADR-0026's resend rule.** Remote settings are resent at the
   device's next report. A network server already holds a class A downlink until the device's
   next uplink, so a resend would queue a second copy, and TTN's community network allows 10
   downlinks a day per device (its fair use policy, quoted under
   [TTN](#phase-5-the-things-network)).
   A write to a delayed-write device is sent once and never resent; it is still stored, pending,
   confirmed by a later report and ended after the limit.
5. **"A Compose profile per transport" meets transports with no container, and a transport on
   without its container.** Only Zigbee2MQTT has a container of its own; generic needs only the
   bundled Mosquitto, and ChirpStack and TTN connect to brokers outside the stack. The dev stack
   and the e2e runs use the Zigbee2MQTT transport with the simulator in place of its container.
   So which transports are on (`SENSABLE_TRANSPORTS`) and which containers run
   (`COMPOSE_PROFILES`) are two lists: Zigbee2MQTT keeps its `zigbee` profile, and the other
   transports need none, since Mosquitto keeps running in every stack as it does now (see
   [Connections](#connections)).
6. **Namespaced IDs meet the 64-character `device_id` columns.** `zigbee:` plus an IEEE address
   is 25 characters and `lora:` plus a DevEUI is 21. The generic transport's own device IDs are
   limited to 48 characters so the namespaced ID fits.
7. **"No careful upgrade path" meets data the owner keeps.** No code reads an old name or an old
   ID, but the owner's readings, settings and history must survive. The database is rewritten by
   one Alembic migration; files the app never writes (`config/sensable.yaml`, `.env`) are edited
   by hand, by the cutover steps of the phase that changes them (phases 0, 1 and 2), and any
   config reference that no longer resolves is logged at startup.
8. **The core names no transport, but the core's UI shows Zigbee2MQTT today** (the banner when it
   is offline, the bridge on the Settings page, the pairing card, the maintenance buttons). Each
   becomes a slot the core renders and a transport fills, as panel kinds fill pages today.

## Terms

* **Transport**: a plug-in for one radio or network server, found in
  `app/src/sensable/transports/<kind>/`. `kind` is the folder name: `zigbee2mqtt`, `generic`,
  `chirpstack`, `ttn`.
* **Namespace**: the prefix of a device ID before the first colon. A transport declares the
  namespaces it produces; ChirpStack and TTN both produce `lora`.
* **Delayed-write device**: a device that takes a write only at some later moment of its own
  choosing (LoRaWAN class A, or a sleeping DIY device whose gateway says so).
* **Spec layers**: override, profile, self-description, inference; see
  [Property specs](#property-specs).

## Behavior

### The transport contract

A transport folder exports `transport`, found by `discover("sensable.transports", "transport")`
(`app/src/sensable/discovery.py`), which already fails naming a folder whose export's `kind` is
not its name. The export provides:

| Member | What it is |
|---|---|
| `kind` | The folder name |
| `title` | Shown in the UI: "Zigbee2MQTT", "Generic MQTT", "ChirpStack", "The Things Network" |
| `namespaces` | The ID namespaces it produces |
| `id_pattern` | The pattern every ID it produces matches after the namespace (below) |
| `experimental` | True for ChirpStack and TTN until tested on hardware |
| `capabilities` | A set of flags, below |
| `settings_model` | A pydantic settings model read from the environment with the prefix `SENSABLE_<KIND>_` (its broker URL, user, topics, device cap and anything else it needs; from phase 2c, while in 2a the Zigbee2MQTT transport reads today's keys); setup passes to the app the fields the transport's `setup` hook answers |
| `provisional(id)` | Whether an ID stands for a device the transport has not listed yet (Zigbee2MQTT's `unknown-<hash>`); such a device is neither listed nor removed, and a `DeviceSeen` may replace it |
| `router` | Optional: a FastAPI router mounted under `/api/v1/transports/<kind>/` while the transport is enabled, for features only this transport has |
| `build(plugin, settings, core)` | Returns the running transport, given its export, its settings and the core: the registry and the storage, a publish that applies the topic refusal below, the live bus, the audit log, the feature flags and its own connection's state |
| `setup` | Optional (from phase 2c): used by `./sensable setup` and `check` when the transport is enabled; validates its keys, names its Compose profile and overlay (from phase 3a), Mosquitto users, ACL lines, Pomerium routes and certificate names, and writes its own files (Zigbee2MQTT's `configuration.yaml`); see Phase 2c |

The running transport provides:

| Method | Contract |
|---|---|
| `subscriptions()` | The MQTT topic filters to subscribe to, with their QoS |
| `size_limits()` | Topic filters whose messages may exceed 64 KiB, each with its own limit; the core matches a received message's topic against them, first match first, and holds every other message to 64 KiB |
| `parse(topic, payload, now, retained)` | The neutral events the message means, in order; an empty list for a message it ignores; raises `ParseError` for a message it cannot read, which the core counts and logs. Performs no I/O. `retained` is the message's retain flag (from phase 3a; Zigbee2MQTT ignores it) |
| `write(device, key, value)` | Publishes one command or settings change. Raises `RuntimeError` when it cannot be sent now |
| `confirms(device, key, value, report)` | Whether a report carries a written value (ADR-0026's rule, unchanged) |
| `delayed(device)` | Whether this device takes writes late |
| `health()` | The transport's own status for the UI: `connected`, `upstream` (`online`, `offline` or null), labeled `facts` for the Settings page (Zigbee2MQTT: version, coordinator, channel) and a `details` object only the transport's own web code reads (Zigbee2MQTT: `permit_join`, `permit_join_end`) |
| `rename(device, name, actor)`, `remove(device, force, actor)` | Only with the `rename` and `remove` flags. `rename` answers the name it took; both audit as `actor` and raise `TransportError(status, detail)`, which the route answers |
| `firmware(device)`, `check(device)`, `update(device)` | Only with the `firmware` flag ([firmware-updates.md](firmware-updates.md)). `firmware` answers the device's status from its stored state, or null, with no I/O; `check` and `update` send the request and answer a future of its answer, raising `RuntimeError` when it cannot be sent now |

Which properties are settings and which take commands is the core's decision, made from the
resolved spec (see [Property specs](#property-specs)), with ADR-0026's rule for Zigbee2MQTT moved
into the core unchanged (`setting_type` in `app/src/sensable/remote/__init__.py`): a property is
a setting when its resolved spec is not derived, is reported and settable, has category
`config`, and is numeric, binary with both values, or enum; a property takes commands when it is
settable and not a setting. The transport only writes. ADR-0026's `handles` and `settings` go:
the device's owning transport handles it.

Capability flags:

| Flag | Meaning | zigbee2mqtt | generic | chirpstack | ttn |
|---|---|---|---|---|---|
| `complete_list` | Publishes its whole device list; a device of its own missing from it is marked removed | yes | no | no | no |
| `pairing` | Permit join and the join progress card | yes | no | no | no |
| `rename` | Renames the device at the radio (ADR-0016) | yes | no | no | no |
| `remove` | Removes the device at the radio | yes | no | no | no |
| `maintenance` | Re-interview and reconfigure (ADR-0022) | yes | no | no | no |
| `raw_messages` | The device page's raw-message view | yes | no | no | no |
| `firmware` | Firmware status, check and update ([firmware-updates.md](firmware-updates.md)) | yes | no | no | no |
| `commands` | `write` for commands | yes | yes | yes | yes |
| `settings` | `write` for settings | yes | yes | yes | yes |

A device without `rename` keeps its Sensable label (ADR-0024) as its only name to change.

Neutral events; each one about a device names its namespaced device ID:

| Event | Carries | The core then |
|---|---|---|
| `DeviceSeen` | name, model, vendor, description, power source, role, its self-described specs or none, and optionally the ID of a provisional device it replaces | creates or updates the device, owned by this transport; a replaced provisional device's state and last seen move to it and the provisional one is deleted (Zigbee2MQTT's `unknown-<hash>` placeholders, which `Registry.apply_catalog` and `Storage.sync_catalog` handle today) |
| `DeviceList` | every ID the transport knows (`complete_list` only) | marks the transport's own other devices removed |
| `Report` | the values, the raw payload, whether it is a republish, and the device's name for a device the core does not know | does what `Ingest._state` does now: derived values, readings, alerts, rules, write confirmation |
| `Availability` | `online` or `offline`, and the device's name as for `Report` | does what `Ingest._availability` does now |
| `Health` | a change in `health()` | publishes the `transport` live event |
| `WriteFailed` | the ID of the request the network server failed | ends that request `failed` |
| `PairingOpened` | the email of the Sensable user whose request opened the join window, or none | pushes to every admin but that user ([pairing-push.md](pairing-push.md)) |

The core refuses an event whose ID, or whose replaced provisional ID, is outside the transport's
namespaces or does not match its `id_pattern`, and a replacement of a device the transport does not
own: the event is dropped, counted in `sensable_transport_dropped_total` (labeled by transport and
reason) and logged naming the transport. The patterns: Zigbee2MQTT `0x` and 16 lower-case
hexadecimal digits, or `unknown-` and 16; generic as under [The generic JSON
schema](#the-generic-json-schema); ChirpStack and TTN a DevEUI, 16 lower-case hexadecimal digits.

A topic Sensable publishes is built only from stored identifiers: the ID (checked as above),
Zigbee2MQTT's friendly name (from Zigbee2MQTT's own device list) and TTN's device ID (checked by
TTN's ID rule, below). Before any publish, the core refuses a topic with an empty segment or one
holding `+` or `#`.

Any event for an ID the core does not know (`DeviceSeen`, a report or an availability change)
creates the device first, as an availability message does today, so that the first report is enough
for it to appear, unless the transport already owns its cap of devices
(`SENSABLE_<KIND>_MAX_DEVICES`, default 500): then the event is dropped, counted and logged.

A device belongs to the transport that last sent an event for it, stored in `devices.transport`
(added by phase 1) on every event, which keeps its history when a LoRaWAN device moves from one
network server to the other. Writes go to the owning transport; `DeviceList` and the device cap
count only the transport's own devices.

A message larger than its topic's limit (64 KiB unless the transport's `size_limits` raise it) is
dropped before `parse`, counted and logged naming the transport and topic. Zigbee2MQTT subscribes
to `<base>/#` and raises the limit for `<base>/bridge/devices` and `<base>/bridge/definitions` to
8 MiB: the retained device list holds every device's full description, so a real install's list
can pass 64 KiB, and the definitions, which Sensable ignores, already do.

### Connections

Each enabled transport gets one MQTT client, run by the core: the reconnect loop now in
`Ingest.run`, with the transport's URL (`mqtt://` or `mqtts://`), user, password file and a
client ID of `sensable-<kind>`. Messages are handed to that transport's `parse`; the core applies
the events in order. A transport whose broker is down shows as disconnected on the Settings page;
the others carry on. A `mqtts://` connection verifies the broker's certificate against the
system's trust store, with no option to skip it.

Phase 2a brings the connections and `SENSABLE_TRANSPORTS`; the per-transport settings keys,
`secrets/transports/` and the `check` and setup validation below arrive with phase 2c, and until
then the Zigbee2MQTT transport reads today's `SENSABLE_MQTT_*` keys.

`SENSABLE_TRANSPORTS` in `.env` is the list of enabled transports (none when unset), comma-separated
like the other list settings, and passed to the app by setup as a JSON array (`render_app` in
`app/src/sensable/setup.py` writes `data/app.env`; [env-passthrough.md](env-passthrough.md),
rule 4). A name in it that is not an installed transport fails
`check`, setup and startup, naming it. Setup also passes each enabled transport's own settings keys,
the fields of its `settings_model` that its `setup` hook answers, which amends
env-passthrough.md's allow-list.

`COMPOSE_PROFILES` stays the list of containers to run, and is separate: the dev stack and the
e2e runs enable `zigbee2mqtt` with the simulator standing in for Zigbee2MQTT, so the transport
is on while its container is off. The Zigbee2MQTT container keeps its `zigbee` profile, and
Mosquitto keeps running in every stack, unprofiled, as now. The other direction is refused:
`check` and setup fail when `zigbee` is in `COMPOSE_PROFILES` but `zigbee2mqtt` is not in
`SENSABLE_TRANSPORTS`, since setup would write no configuration for the container.

Credentials are files under `secrets/transports/`, mounted read-only into the app as one
directory (`/run/secrets/transports/`), so a transport that is off needs no secret file and
Compose's static `secrets:` list does not grow per transport. They are never logged. The two
transports on the bundled broker, `zigbee2mqtt` and `generic`, both connect as Mosquitto user
`sensable` with the password setup writes to `secrets/transports/mosquitto.txt`, which is also
the file setup hashes for that user's Mosquitto entry; ChirpStack's is `chirpstack.txt` and TTN's
API key `ttn.txt`. Passwords the app does not use, such as the generic gateway's
`secrets/mqtt_generic.txt`, stay outside `secrets/transports/`.

### Property specs

`PropertySpec` keeps its fields. Its Zigbee2MQTT names become neutral:

| Was | Becomes |
|---|---|
| `flatten_exposes`, `parse_bridge_devices` in `catalog.py` | the Zigbee2MQTT transport's own parser |
| `catalog.py` | `properties.py` (`PropertySpec`, `DeviceInfo`, `infer_spec`, `DIAGNOSTIC`); `placeholder_id` moves to the Zigbee2MQTT transport |
| `DeviceInfo.ieee_address` | `DeviceInfo.id` |
| `ACCESS_STATE`, `ACCESS_SET`, `ACCESS_GET` | `REPORTED`, `SETTABLE`, `GETTABLE`, with the same bit values |
| "exposes" in core code, comments and the API's descriptions | "property specs" |

A device's spec for a property is built field by field from the first layer that sets the
field:

1. **Override**: an admin's per-device, per-property values, stored in a new table
   `property_overrides` (`device_id`, `property`, `fields` JSON). The fields an override may set
   are `label`, `unit`, `type` (`numeric`, `binary`, `enum`, `text`), `category` (`config`,
   `diagnostic` or none), `value_min`, `value_max`, `value_step`, `value_on`, `value_off`,
   `values` and `settable`. Changing an override changes how later reports are read; stored
   readings are not rewritten, and a unit override relabels rather than converts.
2. **Profile**: deferred.
3. **Self-description**: the transport's `DeviceSeen` specs.
4. **Inference**: `infer_spec`, as now.

Routes, admin only: `PUT /api/v1/devices/{id}/properties/{property}/override` (the fields, each
validated as above; 422 naming the field otherwise) and `DELETE` of the same path. Each writes an
audit entry. The device page lists each property's resolved spec and, for an admin, an **Edit**
form that shows which layer each field came from. A property an override makes settable is still
written only with device control on and by an operator.

How an override is held and checked (phase 2b):

* **Merging.** The override replaces only the fields it names, on top of the property's spec from
  the lower layers; `settable` sets or clears the settable bit of `access`. `PUT` replaces the
  property's whole override. A field left out comes from the layer below; a field given as `null`
  is overridden to none. `label`, `unit`, `category`, `value_min`, `value_max`, `value_step`,
  `value_on`, `value_off` and `values` may be `null`; `type` and `settable` may not.
* **Which properties.** An override applies to a property the device has: one its transport
  described, or one inferred from a report. A `DeviceSeen` keeps the inferred specs of properties
  it does not describe, so a device-list message no longer drops them until the next report;
  inferred specs are not stored, so after a restart they return with the device's first report.
  An override cannot create a property ([#214](https://github.com/sjlxndr/sensable/issues/214)).
  A stored override waits for its property and applies once the property is described or inferred
  again. The registry keeps each property's spec from the layers below, with its `source`, apart
  from the resolved spec: clearing an override restores the spec below, and a `DeviceSeen` replaces
  only the described specs. The override is merged into the resolved specs only: never into the
  stored `devices.properties` row, and never into `DeviceInfo`.
* **Derived properties** are computed from the specs below the override, so an override never adds
  or removes one (a `unit` override on `temperature` leaves `dew_point` as it was), and a derived
  property cannot itself be overridden.
* **Refusals** of `PUT`, in this order: 403 for a non-admin; 422 for a body that is invalid by
  itself; 404 for an unknown device; 409 for a device not in its transport's device list; 404 for
  a property the device does not have, 409 for a derived one; then 422 for a check on the spec the
  override produces. `DELETE`: 403, 404 for an unknown device, 409 for a device not listed, then
  404 where no override is stored. Each 422 names the field in its `errors` (the body itself, for
  a body naming no field).
* **What is a 422**: a field name not in the list; a body naming no field; a field of the wrong
  JSON type; `type` or `settable` given as `null`; `type` other than
  `numeric`, `binary`, `enum` or `text`; `category` other than `config`, `diagnostic` or `null`; a
  number that is not finite; `value_step` not above zero; `label` or `unit` empty or longer than 60
  and 16 characters; `values` empty, longer than 64 entries, or holding anything but numbers and
  strings of 1 to 64 characters; `value_on` or `value_off` other than a string of 1 to 64
  characters, a number or a boolean; and, on the spec the override produces, `value_min` above
  `value_max`. Where the override names `type`, `value_on` or `value_off`, a binary result must
  have both values; where it names `type` or `values`, an enum result must have values. A
  harmless override, such as a label alone, is never refused for what the lower layers lack, and
  a stored override is not checked again when a lower layer changes later.
* **What changes.** Later reports are stored with the resolved spec: a binary property's
  `value_on` and `value_off` decide its stored 1.0 and 0.0. A `unit` relabels and converts
  nothing; the web converts a temperature only where the resolved unit is `°C`, as now.
  `diagnostic` also follows the property's name (`battery`, `linkquality` and the like) and, for
  `voltage`, its unit (`mV` is diagnostic), so a `category` of none does not make those
  non-diagnostic, and a `unit` override on `voltage` can change it. Nothing saved on the device is
  checked again or removed, and an alert rule reads the resolved unit. An automation writes nothing to an output whose
  property no longer qualifies as one (a writable binary property with both values, not a
  setting, as `can_be_output` decides), as it already writes nothing to a hidden device, and acts
  again once the property qualifies.
* **Writes.** A numeric, binary or enum property an override makes settable takes commands on a
  transport with the `commands` capability, or, with `category: config` and reported, becomes a
  remote setting (as `setting_type` decides), behind the same checks as any other: device control
  on and the operator role. A text property stays refused, as commands to text are now.
* `property_overrides` has the key (`device_id` up to 64 characters, `property` up to 128),
  `fields` JSON and `updated_at`, and, like the other per-device tables, no foreign key.
* `GET /api/v1/devices` and `/devices/{id}` give each property `source` (`self-description`,
  `inference` or `derived`: the layer below any override), `override` (the stored fields, or
  null) and `below`: where an override is stored, an object keyed by each field it names, holding
  that field's value in the spec below the override (`settable` as a boolean, whether that spec is
  settable; a field that spec lacks as null), else null. `PUT` answers the property the same
  way. A field's layer is `override` when the override names it, else the
  property's `source`. `docs/api/openapi.json` is regenerated, and the `/events` description says
  `catalog` also marks an override change.
* Setting or clearing an override publishes the `catalog` live event with `count` 1. It is audited
  as `property_override.set` (the fields as the detail) and `property_override.delete` (no
  detail), with the target `<device_id>|<property>`.
* The device page's **Properties** section, under Device, lists to every user each property with
  its label, type, unit, range or values, whether it is settable, and its layer. An admin gets
  **Edit** on each property that is not derived, for a device in its transport's device list: a
  form with a row per field, each either **From <layer>** (showing the inherited value) or set
  (to a value, or to none where the field allows it). **Save** sends only the fields set, and
  **Clear override** shows when an override exists. The form is keyed by device and property, so
  an edit in progress survives the `catalog` reloads.
* The inherited value of a field the stored override names comes from `below`; an inherited
  value that is none shows **From <layer>** alone. `value_on` and `value_off` each have a type,
  **Text**, **Number** or **True/false** (a choice of `true` or `false`); `values` is a list of
  entries, each with its own value and a type of **Text** or **Number**, added with **Add value**
  and removed one at a time with its own **Remove**. A type starts as the JSON type of the value
  the form opens with, or Text where there is none, and each value is sent as its type: `1` as
  Text is the string `"1"`, and a value may hold a comma. Text is sent exactly as typed, spaces
  included; Number text is read without its surrounding spaces. An empty Text or Number value of
  `value_on` or `value_off`, and a list with no entries, are sent as `null`; an empty Text entry
  is sent as an empty string, for the server's 422. A Number that is empty in a list entry, or
  whose text is not a finite number, is refused in the form, naming the field, and nothing is
  sent. After **Add value**, focus moves to the new entry's value; after a removal, to **Add
  value**.

### Writes to delayed-write devices

For a device where `delayed(device)` is true:

* A command (`POST /api/v1/devices/{id}/commands`) is stored and tracked by the remote-settings
  machinery (`app/src/sensable/remote/`), in the same table, which gains a `kind` column
  (`setting` or `command`). It answers 202 with the request, as a settings change does now.
* It is sent once. A report carrying the value ends it `applied`; past `remote_limit` (24 h by
  default) it ends `not_confirmed`; a newer request for the same property ends it `replaced`.
* Settings changes to such a device follow the same rule: sent once, never resent.
* A transport that learns a downlink failed emits `WriteFailed` with the request's ID (TTN: from
  the correlation ID Sensable put on the downlink); a failure it cannot tie to a request is
  logged and ends nothing.
* The device page shows a pending command the way it shows a pending setting.
* A rule ([automations.md](automations.md)) may not name a property of a delayed-write device as
  its output: the rule form does not offer it, and the API refuses it with 422.

Commands to every other device keep ADR-0023's in-memory tracking, unchanged.

### Zigbee2MQTT-only features

These move into `app/src/sensable/transports/zigbee2mqtt/` and `web/src/transports/zigbee2mqtt/`,
behind the flags above:

* pairing: permit join (`/bridge/permit-join` becomes
  `/api/v1/transports/zigbee2mqtt/permit-join`), the pairing card and its live `pairing` event,
  whose device IDs carry the `zigbee:` prefix, and the `pairing` feature flag's effect;
* `./sensable pair`, which stays in the CLI and refuses with a message when `zigbee2mqtt` is not
  in `SENSABLE_TRANSPORTS`;
* re-interview and reconfigure, and their tracking (ADR-0022, ADR-0023 phase 2):
  `/devices/{id}/interview`, `/devices/{id}/configure` and `/maintenance` move under
  `/api/v1/transports/zigbee2mqtt/`;
* the Pomerium route to the Zigbee2MQTT frontend (`SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`) and its
  local CA name;
* the bridge's version, coordinator and channel on the Settings page, and the "Zigbee2MQTT is
  offline" banner, which becomes "<title> is offline" for any transport whose `health()` says so.
  `GET /api/v1/site` answers `transports` (each transport's `health()`) in place of `bridge`.

Rename (`PUT /devices/{id}/name`), remove (`DELETE /devices/{id}`) and the raw-message view
(`GET /devices/{id}/messages`) stay core routes at the same paths. Each calls the owning
transport, and answers 409 naming the transport when it lacks the flag.

With the `zigbee2mqtt` transport not enabled, the pages, routes and banners above do not appear
(phase 2a); `./sensable pair` refuses, and setup writes no Zigbee2MQTT config, Pomerium route or
CA name and checks no coordinator (phase 2c).

A device whose owning transport is not enabled keeps its history, readings, labels, location and
alerts (it goes stale like any quiet device). Commands, settings, rename, remove and the
raw-message view answer 409, "<title> is not enabled"; the remote-settings sweep ends its pending
requests `cancelled` within its 60 s sweep, as it does now for a device no transport handles, and
as it still does for a device its transport unlisted. A transport that is enabled but lacks a
flag answers 409, "<title> does not support <action>". For a device whose transport is not
enabled, these 409s replace the 404 "device not found" that `RemoteSettings.request` answers
today. Each route keeps its gates and their order up to the device lookup, and the 409s come
right after it, before anything else the route checks: commands and settings check the operator
role (403), then device control (403), then the device (404), then the 409s; remove checks the
admin role (403), then `features.pairing` (403), then the device (404), then the 409s.

### The generic JSON schema

Published on the bundled Mosquitto, under `SENSABLE_GENERIC_BASE_TOPIC` (default `sensable`). A
device ID is the topic segment `<id>`, 1 to 48 characters from `A-Z a-z 0-9 _ -`; the device's
Sensable ID is `generic:<id>`. A message on any other topic under the base, or with an ID outside
that pattern, raises `ParseError` and is counted with the reason `parse`.

| Topic | Direction | Payload |
|---|---|---|
| `<base>/<id>/state` | gateway to Sensable | A JSON object of property to value, like a Zigbee2MQTT state message |
| `<base>/<id>/availability` | gateway to Sensable | `online` or `offline`, plain text, in lower case; anything else is ignored |
| `<base>/<id>/meta` | gateway to Sensable, retained | Optional self-description, below |
| `<base>/<id>/set` | Sensable to gateway | A JSON object of property to value |

The meta message:

```json
{
  "name": "Shed sensor",
  "model": "ESP32-C3 + SHT41",
  "vendor": "DIY",
  "power_source": "battery",
  "delayed_writes": false,
  "properties": [
    {"property": "temperature", "type": "numeric", "unit": "°C"},
    {"property": "interval", "type": "numeric", "unit": "s", "category": "config",
     "settable": true, "value_min": 10, "value_max": 3600}
  ]
}
```

Each property entry takes the fields an override takes, plus `property`. An invalid meta message
is ignored, logged naming its topic, and the device's last good self-description stays. With no
meta, the device's specs come from inference and overrides.

How Sensable reads each message (phase 3a, which settles
[#215](https://github.com/sjlxndr/sensable/issues/215)):

* **Subscriptions.** Sensable subscribes to `<base>/+/state`, `<base>/+/availability` and
  `<base>/+/meta`. A message on any other topic raises `ParseError`.
* **Retained state.** ESPHome retains its state messages by default, and the broker replays a
  retained message on every connect. A retained `state` is a republish (`Report.republish`) when
  every key left after the name bound and the property bound below is already held with the same
  JSON text (compared as Zigbee2MQTT's `is_republish` compares, so `1` and `1.0` differ): it
  confirms pending writes and stores no reading. Any other retained `state`, such as one a device
  published while Sensable was down, is read as a report. `Connection.run` in
  `app/src/sensable/connections.py` reads the flag from aiomqtt's message and passes it through
  `Connection.handle` and `Transports.handle`, which default it to false, so callers that pass none
  are unchanged.
* **At most 64 properties a device.** What is counted is the keys of the device's held state
  (`Device.state`, derived values included), which is stored and survives a restart. In a `state`
  object, a key the held state does not have is dropped, like a key outside the name bound, once the
  held state has 64 keys. New keys are taken in the order the object lists them until the held state
  reaches 64, and the rest are dropped. Values derived from the reported ones (dew point and
  absolute humidity, for a device whose meta gives temperature in °C and humidity in %) are added
  after `parse`, so they can carry the held state to 66.
* **Property names.** A key of a `state` object, and a meta entry's `property`, is 1 to 64
  characters with no control character: the bound alert rules already put on a property name
  (`MAX_PROPERTY` in `app/src/sensable/alert_config.py`), within the 128 characters the
  `readings.property` column holds. In a `state` object, a key outside that bound is dropped and
  the other keys are read, as a value that is not a JSON scalar is. A number that is not finite
  (`NaN`, `Infinity`, or an exponent too large for a float, which the JSON reader accepts) counts
  as not a scalar and is dropped; `null` is a scalar and is kept.
* **The meta's fields.** `name` (the device's name, trimmed and checked by `clean_text` in
  `app/src/sensable/text.py`: 1 to 60 characters with no control character), `model` and `vendor` (1
  to 64 characters each), `power_source` (`battery` or `mains`), `delayed_writes` (a boolean) and
  `properties` (at most 64 entries, no `property` named twice). Each entry takes `property` and
  `type`, both required, and any of the other fields an override takes, each typed and bounded
  exactly as an override's field is (`PropertyOverrideIn`, formerly in
  `app/src/sensable/api/schemas.py`): one check serves both. Any other key, at the top or in an
  entry, makes the meta invalid. A field given as `null` reads as left out, since a
  self-description has no layer below it to override; `type` may not be `null`; neither may
  `settable`, which the override's check already refuses. An entry with `settable: true` is
  reported and settable; every other entry is reported only. The override's checks of the spec it
  produces apply to each entry too: `value_min` above `value_max`, a `binary` without both
  `value_on` and `value_off`, and an `enum` without `values` are invalid (formerly
  `_check_produced` in `app/src/sensable/api/routes.py`). Both checks, the fields' and the
  produced spec's, move to `app/src/sensable/properties.py` (`PropertyOverrideIn` and
  `check_produced`), so the transport imports nothing from the API;
  the produced-spec check answers the field and the reason rather than raising, and the route
  answers 422 where `parse` raises `ParseError`.
* **An invalid meta** (not a JSON object, or any field outside the rules above) raises
  `ParseError`, which the core counts with the reason `parse` and logs naming the topic; the
  device's last good self-description stays. An empty `meta` payload, which is how MQTT clears a
  retained message, clears the device's self-description: its specs come from inference and
  overrides again, and its name is its ID segment. The broker passes the empty message only to
  clients connected at the time, so a clear sent while Sensable is disconnected is missed, and
  the stored self-description stays until the next meta. An empty `meta` for a device Sensable does
  not know creates nothing.
* **Meta first.** A meta for a device Sensable does not know yet creates it, listed, with its
  described specs and no readings (`DeviceSeen`), as the device cap allows.
* **`delayed_writes`.** Until phase 3b, a meta with `delayed_writes: true` is invalid, and
  `delayed(device)` answers false for every generic device.
* **Names.** A device with no valid meta, or a meta without `name`, is named by its ID segment. A
  generic device's name may equal another device's, of any transport: the name then counts as
  shared, as two Zigbee2MQTT devices' names already do, and refers to neither.
* **Writes.** `write` publishes `{key: value}` on `<base>/<id>/set`, the ID segment checked as
  above; `confirms` is ADR-0026's rule (`confirms_by_spec` in `app/src/sensable/remote/`), as for
  Zigbee2MQTT.
* **Health.** `upstream` is null, since no bridge is online or offline, and `facts` is empty.

The schema is published as a document of its own, `docs/transports/generic.md`. ESPHome and
Tasmota do not publish this shape by themselves; the document shows how to publish it from each
(their MQTT publish actions or rules) and from a gateway, and how a device on the network reaches
the broker (below).

Setup adds a Mosquitto user `generic` (password in `secrets/mqtt_generic.txt`) that may publish
`<base>/+/state`, `<base>/+/availability` and `<base>/+/meta` and subscribe to `<base>/+/set`;
Sensable's own user may subscribe to the first three and publish only the last. With `dev` on,
`simulator` may read and write under `<base>/#`, as it may under Zigbee2MQTT's base.

**Reaching the broker from the network** (phase 3a,
[ADR-0036](../adr/0036-mqtt-on-the-network-for-generic-gateways.md)). Mosquitto publishes no host
port unless the owner opts in. The opt-in is a Compose overlay, `compose.generic-lan.yaml`, loaded
through `COMPOSE_FILE` in `.env` as `compose.proxy.yaml` is. It publishes Mosquitto's plain MQTT
listener on `${SENSABLE_GENERIC_MQTT_BIND}:${SENSABLE_GENERIC_MQTT_PORT:-1883}`, and Compose refuses
it when `SENSABLE_GENERIC_MQTT_BIND` is unset. Docker publishes no port from a container whose only
networks are internal, and `mqtt` is internal, so the overlay also attaches Mosquitto to a network
of its own, `mqtt-lan`, which no other service joins; that network gives the broker a route out of
the host as well. Anonymous login stays refused and every user stays held to its ACL, but passwords
then cross the network unencrypted. A TLS listener is deferred
([#359](https://github.com/sjlxndr/sensable/issues/359)). A transport's `setup` may name such an
overlay (`overlay`, as it names `profile`), and setup and `check` refuse the overlay in
`COMPOSE_FILE` while its transport is not enabled, naming both, as they refuse a profile.

The generic transport's setup keys: `SENSABLE_GENERIC_BASE_TOPIC` (default `sensable`, checked as
Zigbee2MQTT's base topic is) and `SENSABLE_GENERIC_MAX_DEVICES` go to `data/app.env` with
`SENSABLE_GENERIC_PASSWORD_FILE`, always `/run/secrets/transports/mosquitto.txt`;
`SENSABLE_GENERIC_MQTT_BIND` and `_MQTT_PORT` are read by Compose only. Its settings model also
reads `SENSABLE_GENERIC_MQTT_URL` (default `mqtt://mosquitto:1883`) and
`SENSABLE_GENERIC_USERNAME` (default `sensable`), which setup does not pass, as for Zigbee2MQTT.
Its setup has no profile and no route, and its `render` notes the `generic` user's password file,
on every setup run. Zigbee2MQTT's base-topic pattern and the broker password path both
transports pass become `BASE_TOPIC` and `BROKER_PASSWORD_FILE` in `sensable.transports`, shared
by the two setups.
It has no web folder: every slot a transport's web code fills is optional.

### Phase 0: the rename

The table in ADR-0028 lists the names; criterion 1 finds any it misses. Living documents are
renamed; accepted ADRs and implemented specs keep their text and file names. The TimescaleDB
role and database names become settings, `SENSABLE_POSTGRES_USER` and `SENSABLE_POSTGRES_DB`,
used by Compose and setup alike, with `sensable` as the default for a new install.

Cutover on the owner's instance, written into the CHANGELOG entry and run once:

1. Stop the stack (`./zbui down`), and take a backup (`./zbui backup`).
2. Pull the release; rename `config/zbui.yaml` to `config/sensable.yaml`; with SQLite, rename
   `data/app/zbui.db` (the host path of the container's `/data/zbui.db`) to
   `data/app/sensable.db`, and its `-wal` and `-shm` files with it if a clean stop left any; rename
   each `ZBUI_` key in `.env` to `SENSABLE_`, and each `ZBSIM_` key to `SENSABLE_SIM_`.
3. With `SENSABLE_TLS=proxy`: the stack's alias on the shared network becomes
   `sensable-pomerium`, so point the host's reverse proxy at it; and with no
   `SENSABLE_PROXY_NETWORK` set, the network's default name becomes `sensable-proxy`, which is
   external, so create it (`docker network create sensable-proxy`) and attach the reverse proxy
   to it, or set the variable to `zbui-proxy`.
4. With TimescaleDB: set `SENSABLE_POSTGRES_USER=zbui` and `SENSABLE_POSTGRES_DB=zbui` in
   `.env`, since PostgreSQL ignores the environment on an existing data directory and the only
   superuser cannot rename itself.
5. Rename the GitHub repo to `sjlxndr/sensable` and update the primary checkout's remote.
6. `./sensable up`: setup writes the new MQTT secret, the Mosquitto files and `data/app.env`.

### Phase 1: namespaced IDs and the migration

* One Alembic migration prefixes every stored device ID with `zigbee:`, including Zigbee2MQTT's
  `unknown-<hash>` placeholders, and adds `devices.transport`, set to `zigbee2mqtt`. The phase's
  research searched `app/src/sensable/` for each table and JSON field that holds a device ID;
  the migration rewrites exactly these:
  * `devices.id`;
  * the `device_id` column of `messages`, `readings`, `readings_hourly`, `alert_state`,
    `alert_events`, `device_alerts`, `device_locations`, `device_settings`, `remote_settings`,
    `automation_outputs` and `automation_rules`;
  * `automation_rules.sensor_id`;
  * `alert_state.key`, `<rule_id>|<device_id>`;
  * `audit_log.target` where it names a device: the whole target of the `device.*`,
    `remote_setting.set` and `automation.*` actions and of `bridge.permit_join` (the router it
    was opened through, when there was one), the device half of `alert.ack` and
    `alert.unack` (`<rule_id>|<device_id>`) and of `alert_override.set` and
    `alert_override.delete` (`<device_id>|<rule_id>`);
  * inside stored JSON: the chart kind's `panels.settings` (`lines[].device` and `shade[]`) and
    a stored alert rule's `device` (`alert_rules.spec`; the file's rules hold it as
    `match.device`).

  An audit target or its device half, a JSON reference and a rule's `sensor_id` are prefixed only
  when they are a Zigbee2MQTT ID (`0x` and 16 lower-case hexadecimal digits, or `unknown-` and
  16), since a panel copied from `config/sensable.yaml` may keep a friendly name that named no
  device, and the API stores a rule's sensor as written (#208). `devices.id`, the `device_id`
  columns and `alert_state.key` are always prefixed.
  Device settings, designations, `device_alerts.overrides` (keyed by rule), users' preferences
  and `kv` hold no device ID. The migration names the chart kind, as the migrations already name
  historical kinds.
* History stays as written: `audit_log.detail` and `alert_events.body` are records of what was
  said at the time and keep bare IEEE addresses.
* It runs on SQLite and TimescaleDB; on TimescaleDB, readings in compressed chunks are rewritten
  too.
* The registry, ingest and the Zigbee2MQTT code produce `zigbee:<ieee>` IDs, and the pairing
  event carries them, as `device` in place of `ieee_address`. A request to Zigbee2MQTT's bridge
  (rename, remove, re-interview, reconfigure) names the device by its bare IEEE address.
* A device reference in `config/sensable.yaml` (device keys, panel and rule `device` fields)
  resolves as a namespaced ID first, then as a friendly name. A Zigbee2MQTT device never renamed
  has its IEEE address as its friendly name, so a bare IEEE address is still a valid friendly
  name and is not refused. A friendly name that two devices share resolves to neither, here and
  wherever the registry looks a device up by name (`Registry.get`); a state or availability
  message still goes to the device Zigbee2MQTT last listed under its topic's name. At startup,
  each reference in a section the file still sets that resolves to no device, or to an
  ambiguous name, is logged naming the reference; sections managed in Sensable are already
  logged as ignored.
* The web app encodes device IDs in every URL it builds, and so does the server in the URLs it
  puts in push notifications (`push.py`).
* Cutover, in the CHANGELOG entry: each bare IEEE address in `config/sensable.yaml` that names a
  device whose friendly name is something else becomes `zigbee:<address>`; the startup log lists
  any that were missed.

### Phase 2: Zigbee2MQTT behind the interface

No change for a Zigbee2MQTT install beyond what this section names: the same devices, readings,
alerts, commands, settings, pairing, maintenance and pages, now through the contract above. The
API changes are the moved routes and the changes criterion 36 names, with
`docs/api/openapi.json` regenerated. The owner split the phase into three pull requests, in
this order, on 2026-12-08.

**Phase 2a: the contract and the move**

* The contract, the events, the refusals, discovery of `sensable.transports` and the
  per-transport connection land in the core. Setup passes `SENSABLE_TRANSPORTS` through to the
  app, and a name in it that is not an installed transport fails the app's startup, naming it;
  `check` and setup learn to refuse it in 2c. `.env.example` and the e2e runners' `.env` set
  `SENSABLE_TRANSPORTS=zigbee2mqtt`, since with none set the app connects to nothing; the app then
  logs a warning at startup saying no transport is enabled.
* The Zigbee2MQTT transport's connection uses the client ID `sensable-zigbee2mqtt` in place of
  today's `sensable-sensable`.
* Ingest, the catalog parser, republish detection, the bridge requests, pairing, rename,
  remove, maintenance and the raw-message view move into the `zigbee2mqtt` folder, on the web
  side too.
* ADR-0026's `Transport` protocol is replaced by this contract; `RemoteSettings` asks the device's
  owning transport.
* The `PropertySpec` renames under [Property specs](#property-specs) (`catalog.py` to
  `properties.py`, `DeviceInfo.id`, the access-bit names) land here, since the move takes
  `catalog.py` apart.
* The core's tests use throwaway transports in `app/tests/transports/`, and `.github/kind-removal`
  also deletes every transport folder. Tests of Zigbee2MQTT's own behavior (its parser, bridge
  requests, pairing, rename, remove, maintenance and writes) move into the transport's `tests/`
  folder. The core's and the kinds' tests that today drive the core by feeding Zigbee2MQTT topics
  move onto the throwaway transport, through helpers in `app/tests/transports/` that publish one
  event each (`seen`, `report`, `available`, `listed`) and a neutral copy of
  `fixtures/bridge_devices.json` (the owner's choice, 2026-12-08). First `feed()` keeps working
  through the real `zigbee2mqtt` transport, so the move is checked by the tests as they were, in a
  commit of its own; then the files are converted. The moved tests join the TimescaleDB run.
* The Zigbee2MQTT transport's settings model holds what the app reads: its broker, user, base
  topic, device cap and password file. In 2a their environment names stay as they are today
  (`SENSABLE_MQTT_HOST` and `SENSABLE_MQTT_PORT`, from which it builds the broker URL,
  `SENSABLE_MQTT_USERNAME`, `SENSABLE_MQTT_BASE_TOPIC` and `SENSABLE_MQTT_PASSWORD_FILE`, which
  Compose points at `secrets/mqtt_sensable.txt`); 2c renames them.
* Bundled fixes: an automation rule's sensor is stored as the resolved device ID (#208); the
  Zigbee2MQTT parser refuses a device-list entry whose `ieee_address` is not `0x` and 16 lower-case
  hexadecimal digits, or whose `friendly_name` is not a string of 1 to 255 characters, logging it
  (#209); a topic name that a removed device and a listed device share resolves to the listed
  one, after a restart too (#210).
* The device cap is 500 and not yet settable; 2c makes it `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES`.
* Cutover, in the CHANGELOG entry: add `SENSABLE_TRANSPORTS=zigbee2mqtt` to `.env` and run
  `./sensable up`.

**Phase 2b: property overrides**

* Property overrides, as under [Property specs](#property-specs): the table and its migration,
  the routes and their refusals, the audit entries, `source`, `override` and `below` on each
  property in the API with `docs/api/openapi.json` regenerated, the `catalog` event, and the
  device page's Properties section with its edit form. Its typed value controls and the inherited
  value of a field a stored override names (`below`) are a follow-up pull request (#224).

**Phase 2c: setup, Compose and the CLI**

* `check` and setup validate `SENSABLE_TRANSPORTS` and the profile rule under
  [Connections](#connections); setup writes Zigbee2MQTT's config, its Mosquitto user and ACL, its
  Pomerium route and its local CA name only with `zigbee2mqtt` enabled, through the transport's
  `setup` hook.
* Compose: the app mounts `secrets/transports/`; Mosquitto and the app's dependency on it are
  unchanged.
* Zigbee2MQTT's environment keys move under its prefix. In the app's environment only (not
  `.env` keys: Compose and setup never set them), `SENSABLE_MQTT_HOST` and `SENSABLE_MQTT_PORT`
  become one URL, `SENSABLE_ZIGBEE2MQTT_MQTT_URL` (default `mqtt://mosquitto:1883`, the model's
  field `mqtt_url`), and `SENSABLE_MQTT_USERNAME` becomes `SENSABLE_ZIGBEE2MQTT_USERNAME`. In
  `.env`, `SENSABLE_MQTT_BASE_TOPIC`, and
  `SENSABLE_Z2M_*`, `SENSABLE_ZIGBEE_*` and `SENSABLE_SERIAL_GID` become `SENSABLE_ZIGBEE2MQTT_*`
  (`SENSABLE_ZIGBEE2MQTT_CHANNEL`, `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`, and so on); the MQTT
  password moves to `secrets/transports/mosquitto.txt`. The device cap becomes settable as
  `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES`.
* `./sensable` takes the image name and version as Compose does, and the base topic from what
  setup wrote, not from the shell alone (#150), and `pair` refuses without `zigbee2mqtt` enabled.
* Setup and `check` refuse a `SENSABLE_*` key in `.env` that nothing reads, so a key left under
  its old name fails setup rather than falling back to a default.
* `.env.example`, README.md, docs/exposure.md, docs/hardware-day.md and `tests/e2e/proxy.sh`
  use the new names.
* Cutover, in the CHANGELOG entry: rename the keys above in `.env`, run `./sensable build`, then
  `./sensable up`, and delete `secrets/mqtt_sensable.txt`.
* Bundled: docs/hardware-day.md qualifies its sentence that names must match
  `config/sensable.yaml` for labels, locations and rules to apply: it holds only for what is still
  set in that file (#176). 2c edits that file for the renames.

How setup works with transports (phase 2c):

* **The hook.** A transport's export may carry `setup`, an object with `profile` (the Compose
  profile that runs its container, or none), `keys` (every `.env` key it, its Compose service or
  the CLI reads for it) and `plan(env)`. Setup and `check` call `plan` for each enabled
  transport, with setup's own reader of `.env` (which, as for every key setup reads, falls back to
  setup's process environment) limited to the transport's `keys`, so reading any other key is an
  error; the site's domain; whether the `dev` profile is on; and a way to record an error naming a
  key. `plan` validates the transport's keys and answers its part: the
  keys and values setup writes to `data/app.env` for the app (fields of its `settings_model`,
  under its prefix); the Mosquitto users it needs besides `sensable`, each with the password file
  `secrets/mqtt_<user>.txt`; its ACL lines by user (its own users', `sensable`'s and, with `dev`
  on, `simulator`'s); its admin-only Pomerium routes (from host, to URL, WebSockets allowed or
  not); its certificate names for the local CA; and a `render` that writes its own files and
  returns notes. `check` calls `plan` and not `render`, and writes nothing. A transport without
  `setup` gets nothing written by setup. Core setup names no transport, and finds them as the app
  does (`installed()`, or the ones a test passes).
* **The app keys** a hook answers follow env-passthrough.md's rules 5 and 6: each is written to
  `data/app.env` in single quotes, a value holding `'` or ending in `\` is refused naming the key,
  and the values are checked by building the transport's `settings_model` from them alone.
* **Unknown keys.** Setup's known keys are its own, the ones Compose interpolates, the CLI's, the
  pass-through settings, and every installed transport's `keys`. A `SENSABLE_*` key in `.env`
  outside them fails setup and `check`, naming it (`SENSABLE_X is not a setting`). Only `.env` is
  checked, not the process environment, and keys without the `SENSABLE_` prefix, such as
  `COMPOSE_PROFILES`, are not checked. So `SENSABLE_ZIGBEE2MQTT_MQTT_URL` and `_USERNAME` in
  `.env` are refused, since setup would not pass them. A key of an installed transport that is
  not enabled is accepted and not validated.
* **Mosquitto.** Core setup always writes the users `sensable` (password
  `secrets/transports/mosquitto.txt`) and `healthcheck`, and `simulator` with `dev` on; then each
  enabled transport's users. The ACL holds `healthcheck`'s line, `simulator`'s
  `sensable-sim/#` line with `dev` on, and every enabled transport's lines. With no transport
  enabled, `sensable` has no ACL line and so no access.
* **Pomerium.** The renderer's base holds `routes`, the enabled transports' routes, in place of
  `z2m_route` and `z2m_domain`; each is reachable by the base's admins only, as the Zigbee2MQTT
  route is now.
* **Zigbee2MQTT's part**, with the profile `zigbee`: its `data/app.env` keys are
  `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` (default `zigbee2mqtt`) and
  `SENSABLE_ZIGBEE2MQTT_PASSWORD_FILE`, which setup sets to `/run/secrets/transports/mosquitto.txt`,
  always, and `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES` (at least 1; the app's default 500) where `.env`
  sets it. The app's model also reads `SENSABLE_ZIGBEE2MQTT_MQTT_URL` (default
  `mqtt://mosquitto:1883`) and `SENSABLE_ZIGBEE2MQTT_USERNAME` (default `sensable`), which setup
  does not pass: the transport uses the bundled broker, whose user and ACL setup writes for
  `sensable`. Its user is `zigbee2mqtt`, and its ACL lines are today's:
  `zigbee2mqtt` readwrite on `<base>/#`, `sensable`'s read, command and bridge-request lines, and
  `simulator`'s readwrite on `<base>/#`. Its route is today's, from
  `SENSABLE_ZIGBEE2MQTT_DOMAIN` (default `z2m.<domain>`) to the Zigbee2MQTT frontend with
  WebSockets, when `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE` is true; its certificate name is that
  domain, route or not, as now. `render` writes `data/z2m/` as setup does now: `secret.yaml` each
  run, `configuration.yaml` only when it is missing. Its setup-only
  keys, `SENSABLE_ZIGBEE2MQTT_ADAPTER` (one of `ADAPTERS`), `_SERIAL_PORT`, `_BAUDRATE` (an
  integer), `_RTSCTS`, `_CHANNEL` (11 to 26), `_PROXY_ROUTE` and `_DOMAIN`, are validated as the
  `SENSABLE_ZIGBEE_*` and `SENSABLE_Z2M_*` keys are now, only with the transport enabled, and are
  not passed to the app; `_SERIAL_GID`, `_FRONTEND_BIND` and `_FRONTEND_PORT` are read by Compose
  only.
* **`check`.** `./sensable check` runs `docker compose config --quiet`, then the image's
  `sensable setup --check` on the checkout mounted read-only, which runs every validation setup
  runs, transports' included, creates nothing (not even `secrets/`) and writes nothing. So `check`
  now also fails where setup does, on IdP credentials or a proxy mode without its overlay, not
  only on the site config. The `check-config` subcommand, whose only caller this was, is removed.
* **Refusals.** A name in `SENSABLE_TRANSPORTS` that is not installed fails setup and `check`,
  naming it; an installed transport's profile in `COMPOSE_PROFILES` without that transport
  enabled fails both, naming the profile and the transport.
* **The CLI** takes `SENSABLE_IMAGE` and `SENSABLE_VERSION` as Compose does: from its own
  environment, else from `.env` read as setup's `parse_env` reads it (`KEY=VALUE`, `#` comments,
  optional matching quotes, a ` #` comment after an unquoted value), else `sensable` and `local`
  (#150). `pair` reads
  `SENSABLE_TRANSPORTS` and `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` from `data/app.env`, which setup
  wrote from `.env`; it refuses, saying to run `./sensable setup`, when that file is missing, and
  refuses, naming the transport, when `zigbee2mqtt` is not enabled. It still refuses when
  Mosquitto is not running.
* **Compose** drops the `mqtt_sensable` secret and the app's `SENSABLE_MQTT_PASSWORD_FILE`, and
  mounts `./secrets/transports` read-only at `/run/secrets/transports` in the app. The
  `zigbee2mqtt` service reads `SENSABLE_ZIGBEE2MQTT_SERIAL_PORT`, `_SERIAL_GID`, `_FRONTEND_BIND`
  and `_FRONTEND_PORT`; the simulator reads `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` and `_CHANNEL`.
* The core's setup tests use a throwaway transport's hook from `app/tests/transports/`, and
  Zigbee2MQTT's own setup tests move into its `tests/` folder, so they pass with every transport
  folder deleted (`.github/kind-removal`). The test that scans the repository's files for keys
  (criterion 43) is in that folder too, since `compose.yaml` and `.env.example` name its keys.

### Phase 3: the generic JSON transport and the simulator

The schema above, the `generic` Mosquitto user, and the simulator publishing a handful of
generic devices (one with meta, one without, one with a settable property) alongside its
Zigbee2MQTT ones under the `dev` profile: `shed`, whose meta names it "Shed sensor" and describes
its temperature and humidity; `cellar`, with no meta, reporting a temperature; and `tank`, whose
meta names it "Water tank" and describes a `level` and a settable `config` property `interval` (10
to 3600 seconds, 60 at start). Each announces `online`, retained. They live in
`simulator/src/sensable_sim/generic.py`.

The owner split the phase into two pull requests (2026-12-19). 3a is the generic transport, its
setup and network overlay, the simulator's generic devices, `docs/transports/generic.md`, and
storing a device whose first event is an availability change. 3b is
[Writes to delayed-write devices](#writes-to-delayed-write-devices), proven on a generic device
whose meta sets `delayed_writes: true`, and is what phase 4 builds on.

Phase 3a stores a device whose first event is an availability change: `Storage.set_availability`
creates the device's row when it has none, as `Storage.record_state` does for a first report.
Until now only Zigbee2MQTT ran, whose complete list creates every device first.

The simulator publishes three generic devices under `SENSABLE_SIM_GENERIC_BASE_TOPIC` (Compose
passes `SENSABLE_GENERIC_BASE_TOPIC`, default `sensable`): one with a retained meta describing its
temperature and humidity, one with no meta, and one whose meta makes a property settable, which
answers a `set` with a `state` carrying the new value. Without the generic transport enabled the
broker refuses these publishes and nothing else changes. The e2e runners
(`tests/e2e/run.sh`, `tests/e2e/proxy.sh`) enable `zigbee2mqtt,generic`, so the e2e stack has the
three devices too.

The core's tests of `Setup.overlay`, of `retained` and of `Storage.set_availability` creating a row
use the throwaway transports in `app/tests/transports/`, and the generic transport's own tests sit
in its folder, so `.github/kind-removal` passes. Criterion 43's scan of the files that name keys
covers `compose.generic-lan.yaml`.

### Phase 4: ChirpStack

Experimental. Against ChirpStack v4's MQTT integration with JSON encoding (`json=true` under
`[integration.mqtt]` in ChirpStack's configuration file) and its default topic templates:

* Subscribes to `application/<application id>/device/+/event/+`, for the application ID in
  `SENSABLE_CHIRPSTACK_APPLICATION_ID`.
* A DevEUI is 16 hexadecimal digits, stored in lower case as `lora:<deveui>`; any other value in
  `devEui` or in the topic's device segment is refused by the ID check above.
* `up`: `DeviceSeen` from `deviceInfo` (`deviceName` as the name, `deviceProfileName` as the
  model, kept for profiles later), then a `Report` of the decoded payload. An uplink with no
  decoded payload (no codec on the device profile) still updates last seen and stores the raw
  message, and yields no values.
* `status`: a `Report` of `batteryLevel` as `battery` (%) and `margin` as `link_margin`
  (diagnostic).
* `join`: `DeviceSeen`.
* `write`: publishes to `application/<application id>/device/<deveui>/command/down`
  `{"devEui": ..., "confirmed": false, "fPort": <SENSABLE_CHIRPSTACK_FPORT>, "object": {...}}`,
  relying on the device profile's codec to encode it.
* Every ChirpStack device is a delayed-write device (class A); classes B and C are deferred.
* A Protobuf payload raises `ParseError`, is counted, and is logged once per connection
  with the fix (`json=true`).
* Before writing the parser, the phase confirms the configuration key, the uplink's
  decoded-payload field (`object`) and its frame counter against ChirpStack's `integration.proto`
  and configuration reference: the events page's uplink example shows neither field. Fixtures
  written from the documentation prove only that the parser agrees with that reading of it; the
  experimental label stands until a real capture agrees too.
* Fixtures from the documented examples, and a simulator mode publishing them to the bundled
  Mosquitto.

### Phase 5: The Things Network

Experimental. Against The Things Stack's MQTT server:

* `SENSABLE_TTN_MQTT_URL` (the cluster's address from the TTN console),
  `SENSABLE_TTN_APPLICATION_ID` and `SENSABLE_TTN_TENANT` (default `ttn`), with the API key in
  `secrets/transports/ttn.txt`. The user name is `<application id>@<tenant>`. QoS 0 only, which
  is all The Things Stack's MQTT server supports, per its MQTT integration page.
* Subscribes to `v3/<application id>@<tenant>/devices/+/up`, `/join` and `/down/failed`.
* A `device_id` is checked against The Things Stack's ID rule (lower-case letters, digits and
  single dashes, confirmed against its documentation in this phase) before it goes into a topic.
* `up`: `DeviceSeen` from `end_device_ids` (`dev_eui` as `lora:<deveui>` in lower case,
  `device_id` as the name and the downlink address) and `uplink_message.version_ids` (`brand_id` as
  vendor, `model_id` as model, kept for profiles later), then a `Report` of
  `uplink_message.decoded_payload`. An uplink without a valid `dev_eui` raises `ParseError` and is
  counted.
* `write`: publishes to `.../devices/<device_id>/down/push`
  `{"downlinks": [{"f_port": <SENSABLE_TTN_FPORT>, "decoded_payload": {...}, "priority": "NORMAL",
  "confirmed": false, "correlation_ids": ["sensable:<request id>"]}]}`, relying on the device's
  payload formatter to encode it.
* `down/failed` yields `WriteFailed` for the request named by its correlation ID.
* Every TTN device is a delayed-write device. TTN's fair use policy on its community network
  limits each device to 10 downlinks a day ("the downlink messages to 10 messages per day (24
  hours) per node", thethingsnetwork.org's duty-cycle page), which is the second reason writes
  are never resent.
* Fixtures from the documented examples, and a simulator mode publishing them to the bundled
  Mosquitto, with the same limit on what they prove as ChirpStack's.

## Scope

### In scope

Each phase is its own pull request (phase 2 is three: 2a, 2b and 2c, with a follow-up to 2b,
#224; phase 3 is two: 3a and 3b), and each is done when its criteria pass.

**Phase 0**

1. No file that `git ls-files` lists outside `docs/` and `CHANGELOG.md`, other than the test
   that asserts this, names zbui, `ZBUI_` or zbsim in its path or its content (a textual
   property). A cited path under `docs/` is exempt, since records keep their file names. Under
   `docs/`, the living documents are renamed by hand and checked at review, since records and
   this spec name the old names on purpose.
2. With no `app_name` stored, `GET /api/v1/site` answers "Sensable".
3. `./sensable up` on a fresh checkout brings the stack up; the local suite, `make e2e` and
   `make e2e-proxy` pass.
4. The CHANGELOG entry holds the cutover steps.
5. With `SENSABLE_POSTGRES_USER` and `SENSABLE_POSTGRES_DB` set to `zbui`, setup's database URL
   and the rendered Compose config (`POSTGRES_USER`, `POSTGRES_DB`, the `pg_isready` user) all
   use `zbui`.

**Phase 1**

6. A migration test on SQLite and TimescaleDB, with compressed chunks present on TimescaleDB,
   starts from the previous revision with rows in every table and JSON field the phase's list
   names, upgrades, and finds each one prefixed `zigbee:`, the alert keys and placeholders
   included, `devices.transport` set, and `audit_log.detail` and `alert_events.body` unchanged.
7. After the upgrade, a device's readings, alerts, settings, panels, rules and remote settings
   are found under its new ID through the API.
8. A config reference resolves by namespaced ID, then by friendly name; a bare IEEE address
   that is a device's friendly name resolves; a name two devices share resolves to neither; each
   unresolved or ambiguous reference is logged at startup. The CHANGELOG entry holds the phase's
   cutover step.
9. A device page, chart and rule form work for a device whose ID contains a colon (vitest and
   e2e), and a push notification's URL for such a device is encoded.

**Phase 2a**

10. The whole existing suite passes, changed only for moved imports, IDs, the moved routes, the
    changes criterion 36 names, tests of Zigbee2MQTT's own behavior moved into its folder, and the
    throwaway transport's helpers and fixture in place of Zigbee2MQTT feeds in the core's and the
    kinds' tests. The TimescaleDB run includes the transports' tests: 2a adds
    `src/sensable/transports` to `.github/local-suite`'s list and AGENTS.md's.
11. A throwaway transport in the core's tests drives `DeviceSeen`, `DeviceList`, `Report`,
    `Availability` and `WriteFailed` (naming a remote-settings request the test made through the
    settings route) through the core, and the core's tests pass with every kind and transport
    folder deleted (`.github/kind-removal`, and its test in `tests/ci`). No kind's tests import a
    transport.
12. With `zigbee2mqtt` not in `SENSABLE_TRANSPORTS`, the UI shows no pairing, maintenance,
    Zigbee2MQTT status or raw-message view, and an existing Zigbee device keeps its readings while
    its commands and settings (with device control on), rename, remove (with pairing on) and
    raw-message view answer 409 naming the transport as not enabled, and its pending settings end
    `cancelled`. The CHANGELOG entry holds the phase's cutover step.
13. A name in `SENSABLE_TRANSPORTS` that is not an installed transport fails startup, naming it;
    with none enabled the app logs a warning at startup saying so; setup writes
    `SENSABLE_TRANSPORTS` to `data/app.env` as a JSON array.
16. With the throwaway transport's broker down, it shows disconnected on the Settings page and in
    the `transport` live event, and another transport's reports still arrive.
17. An event whose ID or replaced ID is outside the transport's namespaces, or fails its
    `id_pattern`, or replaces another transport's device, is dropped and counted; past the device
    cap a new ID is dropped and counted, by `DeviceSeen`, a report and an availability change alike;
    a message over its topic's limit is dropped and counted, a Zigbee2MQTT device list over 64 KiB
    is read and one over 8 MiB is dropped and counted; a message the transport cannot parse is
    dropped and counted; a write whose
    topic would hold `+`, `#` or an empty segment is refused and nothing is published. Each drop is
    counted in `sensable_transport_dropped_total` with its reason.
18. A test reads the log output of a connection, a failed connection and a parse failure and
    finds no password or key in it; a `mqtts://` connection to a broker whose certificate does
    not verify fails.
30. An automation rule PUT with a sensor's friendly name stores and answers the sensor's ID, and
    the rule is evaluated on that sensor's report (#208).
31. A `bridge/devices` entry with an `ieee_address` that is not `0x` and 16 lower-case
    hexadecimal digits, or not a string, or a `friendly_name` that is not a string of 1 to 255
    characters, creates no device and is logged; the other entries are read (#209).
32. After a restart, a state message on a topic name that a removed device and a listed device
    share reaches the listed device (#210).
36. The API and UI changes of 2a: `GET /api/v1/site` answers `transports` (one entry per enabled
    transport, with its kind, title, experimental flag, capabilities and health) and no `bridge`;
    the `transport` live event carries one such entry and the `bridge` event is gone; `DeviceOut`
    has `transport`; `CommandOut` has no `topic`; `/readyz`'s `checks.mqtt` is true when every
    enabled transport is connected, and with none enabled; the banner names each disconnected or
    offline transport by title; `sensable_mqtt_messages_total` carries a `transport` label and no
    `invalid` kind; and a Zigbee2MQTT state message for a removed device does not list it again.

**Phase 2b**

14. An admin sets and clears a property override; the device's spec shows the override's fields,
    `source` and `override`, and each change is audited and publishes `catalog`. After a
    `value_on` override, the next report stores 1.0 for the new value; a `unit` override leaves
    the derived properties as they were. A stored override applies again after a restart once its
    property is reported, and survives a `DeviceSeen` that does not describe it.
15. On a transport with `commands`, a command to a numeric, binary or enum property an override
    made settable is accepted for an operator with device control on, refused while device
    control is off, and refused for a viewer; with `category: config` it is a remote setting
    instead. An automation writes nothing to an output an override made unwritable.
37. The device page lists each property's resolved spec and its layer to every user; an admin
    edits and clears an override there, the form sends only the fields set, and a non-admin sees
    no **Edit**.
38. Each refusal under [Property specs](#property-specs) has its own test, for `PUT` and, where it
    applies, `DELETE`: 403 for a non-admin (with a schema-invalid body, so it shows 403 comes
    first), 404 for an unknown device, 409 for a device not listed, 404 for a property the device
    does not have, 409 for a derived one, 404 for a `DELETE` with nothing stored, and a 422 for
    each kind of invalid body the list there names.
39. On the override form, `value_on`, `value_off` and each entry of `values` reach the API as the
    type chosen for them: `1`, `true` and a value holding a comma as Text are those strings, Text
    keeps its spaces, `1` as Number is a number, and True/false is a boolean. A type starts as the
    JSON type of the value the form opens with. An empty `value_on` and a list whose entries are
    all removed are sent as `null`; **Add value** adds an entry and moves focus to it, and
    **Remove** removes one and moves focus to **Add value**. A Number that is not a finite number,
    or empty in a list entry, is refused in the form with nothing sent
    ([#220](https://github.com/sjlxndr/sensable/issues/220)).
40. A property with an override has `below` in `GET` and in `PUT`'s answer, an object keyed by
    each field the override names with its value from the spec below (`settable` a boolean, a
    field that spec lacks null), and one without has `below` null; the form shows that value as
    **From <layer>** for a field the override names and the form leaves unset
    ([#221](https://github.com/sjlxndr/sensable/issues/221)).

**Phase 2c**

33. With `zigbee2mqtt` not in `SENSABLE_TRANSPORTS`, setup writes no Zigbee2MQTT config, user,
    ACL, Pomerium route or CA name, `sensable` has no ACL line, and `./sensable pair` refuses
    naming the transport; with no `data/app.env` it refuses saying to run setup. The CHANGELOG
    entry holds the phase's cutover steps.
34. A name in `SENSABLE_TRANSPORTS` that is not an installed transport fails `check` and setup
    naming it; the `zigbee` profile without the `zigbee2mqtt` transport fails `check` and setup
    naming the mismatch.
35. With `SENSABLE_IMAGE` and `SENSABLE_VERSION` set only in `.env`, quoted or not, setup and
    `check` run that image; with the base topic set only in `.env`, `pair` after setup publishes
    under it (#150).
41. Setup generates `secrets/transports/mosquitto.txt` and hashes it for `sensable`, and writes
    `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` and `_PASSWORD_FILE` to `data/app.env`; the app connects with
    them. A non-default base topic reaches the ACL, `data/app.env`, a new
    `data/z2m/configuration.yaml` and the simulator's environment.
    `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES` sets the device cap; one below 1, an adapter not in
    `ADAPTERS`, a channel outside 11 to 26, a baud rate that is not an integer, and a base topic
    holding `'` or ending in `\` each fail setup and `check` naming the key, and `check` creates and
    writes nothing; with the transport not enabled, an invalid setup-only key is accepted. `check`
    fails as setup does on a missing IdP client ID, and `sensable check-config` is no longer a
    command. A transport without `setup` gets no key written to `data/app.env`.
42. With `zigbee2mqtt` enabled and the keys renamed, setup renders what it rendered before 2c,
    pinned by tests holding the expected text: the `data/z2m/` files, the ACL lines, the Pomerium
    route (reachable by the base's admins and not by a listed non-admin) and the certificate
    names. The e2e and proxy e2e runs pass with the renamed keys.
43. A `SENSABLE_*` key in `.env` that nothing reads fails setup and `check` naming it, and nothing
    is written. In Zigbee2MQTT's tests: a test fails when `compose.yaml`, `compose.proxy.yaml` or,
    from phase 3a, `compose.generic-lan.yaml` interpolates (`${SENSABLE_...}`), `./sensable` reads,
    or `.env.example` sets, commented lines included, a `SENSABLE_*` key setup does not know; its
    `plan` reading a key outside its `keys` is an error; and each of its `keys` is read by its
    `plan` or interpolated by Compose.
44. `docker compose config` with the `dev` and `zigbee` profiles shows no `mqtt_sensable` secret
    and no `SENSABLE_MQTT_PASSWORD_FILE` in the app, the app's `/run/secrets/transports` mount, and
    the renamed keys reaching the `zigbee2mqtt` and `simulator` services. No file outside
    `docs/specs/`, `docs/plans/`, `docs/adr/`, `CHANGELOG.md` and the test asserting this names a
    key matching `SENSABLE_MQTT_`, `SENSABLE_ZIGBEE_`, `SENSABLE_Z2M_` or `SENSABLE_SERIAL_GID`
    (a textual property).

**Phase 3a**

19. A generic device appears on its first `state` message, with inferred specs, or on its
    first `meta`, with its described specs; an invalid `meta` leaves the last good one; an empty
    `meta` clears it and names the device by its ID segment.
20. A command and a settings change to a generic device publish on `<base>/<id>/set` and are
    confirmed by a later `state`.
21. An ID outside the pattern, a topic other than the three subscribed, and a `state` payload
    that is not a JSON object, yield nothing and are counted with the reason `parse`; within an
    object, a value that is not a JSON scalar, and a key that is not 1 to 64 characters free of
    control characters, are dropped and the other values are read.
22. Mosquitto's ACL refuses the `generic` user a publish to `<base>/x/set`, and Sensable's user a
    publish to `<base>/x/state` or `<base>/x/meta` (on real Docker, against the ACL setup writes
    and the broker `compose.yaml` pins). MQTT 3.1.1 gives the publisher no error, so the test
    asserts that a reader allowed the topic receives nothing.
23. The simulator's generic devices show on the dashboard in the dev stack.
45. Refusals of the meta, each its own test and each leaving the last good self-description: a field
    an override bounds, outside that bound; `type` missing or `null`; `settable` `null`; `value_min`
    above `value_max`; a `binary` without both `value_on` and `value_off`; an `enum` without
    `values`; a `property` missing, outside the name bound or named twice; more than 64 entries;
    `name` that `clean_text` refuses; `model` or `vendor` not a string of 1 to 64 characters;
    `power_source` other than `battery` or `mains`; `delayed_writes` not a boolean, or `true`; and a
    key not in the schema, at the top or in an entry. A field given as `null`, other than `type` and
    `settable`, reads as left out.
46. A generic device whose first event is an availability message is stored, and is still listed
    with its availability after a restart.
47. A generic device's meta `name` names it; a name another device has makes both names shared.
48. Setup with `generic` enabled writes the `generic` Mosquitto user and the ACL lines above,
    passes `SENSABLE_GENERIC_BASE_TOPIC`, `_MAX_DEVICES` and `_PASSWORD_FILE` to `data/app.env`,
    and refuses a base topic outside Zigbee2MQTT's pattern, naming the key.
49. `docker compose config` with `compose.generic-lan.yaml` publishes Mosquitto's port 1883 on
    `SENSABLE_GENERIC_MQTT_BIND` and `SENSABLE_GENERIC_MQTT_PORT` and joins it to `mqtt-lan`, and
    fails with the bind unset; without the overlay, Mosquitto publishes no port. On real Docker
    with the overlay, a client on the host connects to the published port as the `generic` user,
    and an anonymous connection is refused. Setup and `check` refuse the overlay while `generic`
    is not enabled, naming both.
50. The README lists the generic transport as available and no longer calls MQTT internal only;
    `.env.example` documents its keys and the overlay; `docs/architecture.md` (its network section
    and its transports decision), `compose.yaml`'s header (with the overlay in its list of overlays)
    and `mosquitto.conf` say MQTT is published only with the overlay; the comment on the `mqtt`
    network says the overlay gives the broker a route out through `mqtt-lan`; AGENTS.md's layout
    table lists the overlay; `docs/transports/generic.md` holds the schema, the ESPHome and Tasmota
    examples and the overlay's setup; and `docs/README.md` links it.
51. A retained `state` whose every value Sensable already holds is read as a republish: it
    confirms a pending write and stores no reading; a retained `state` carrying any other value is
    read as a report.
52. A generic device whose held state has 64 keys gains no 65th, before and after a restart: the
    new key is dropped and the other values are read.
53. The e2e runners enable `generic`, and the e2e suite passes with the simulator's generic
    devices present.
54. The simulator's tests: the device with meta publishes it retained, and the settable device
    answers a `set` with a `state` carrying the value.

**Phase 3b**

55. A command and a settings change to a generic device whose meta sets `delayed_writes: true`
    follow [Writes to delayed-write devices](#writes-to-delayed-write-devices), as criteria 25 and
    26 say for phases 4 and 5.

**Phase 4 and phase 5** (each)

24. The documented uplink, status (ChirpStack), join and failed-downlink (TTN) fixtures produce
    the events above.
25. A command to a device is stored, sent once to the documented downlink topic and body,
    shown pending, confirmed by a later uplink carrying the value, and ended `not_confirmed` past
    the limit; no report resends it.
26. A rule cannot name the device's property as its output (422).
27. The transport is labeled experimental on the Settings page and the device page.
28. The simulator mode drives a device through the dev stack end to end.
29. Refusals: a DevEUI that is not 16 hexadecimal digits (ChirpStack and TTN), a Protobuf
    payload (ChirpStack), an uplink without `dev_eui` or with a `device_id` outside the ID rule
    (TTN) are each dropped and counted, and nothing is published for them.

### Out of scope

* Profiles: matching a model to a stored set of specs.
* Pairing, rename, remove or maintenance on any transport but Zigbee2MQTT.
* LoRaWAN classes B and C as anything but delayed-write devices.
* Encoding LoRaWAN payloads in Sensable: decoding and encoding stay with the network server's
  codec or payload formatter.
* Running ChirpStack in the stack.
* More than one instance of a transport (two TTN applications, two Zigbee2MQTT networks).
* Converting stored readings when an override changes a unit or type.
* Rules whose output is a delayed-write device.
* Renaming the API's `friendly_name` field.
* Rewriting history (`audit_log.detail`, `alert_events.body`) to the new IDs.

### Deferred

* Per-model profiles, the second spec layer
  ([#200](https://github.com/sjlxndr/zbui/issues/200)).
* Showing raw messages for transports other than Zigbee2MQTT, conflict 2
  ([#201](https://github.com/sjlxndr/zbui/issues/201)).
* Removing the experimental label from ChirpStack and TTN, after a hardware test of each
  ([#202](https://github.com/sjlxndr/zbui/issues/202)).
* TTN `down/replace`, which would let a newer write replace a queued one at the network server
  ([#203](https://github.com/sjlxndr/zbui/issues/203)).
* Forgetting a device in Sensable on a transport without `remove`, for devices a gateway created
  and no longer reports ([#205](https://github.com/sjlxndr/zbui/issues/205)).
* An override that creates a property the device never reports, for LoRaWAN downlink-only
  settings, before phase 4 ([#214](https://github.com/sjlxndr/sensable/issues/214)).
* A TLS listener for generic gateways on the network, beside the plain one phase 3a publishes
  ([#359](https://github.com/sjlxndr/sensable/issues/359)).

## Threat model

What crosses the boundary: payloads from devices, DIY gateways and network servers, including a
cloud service (TTN) run by a third party.

* **Device and gateway payloads** are controlled by whoever holds the radio or the gateway's
  credentials. They may be malformed, oversized, or claim any ID inside their transport's namespace.
  A message over its topic's limit (64 KiB, or 8 MiB for Zigbee2MQTT's device list and definitions) is dropped
  before parsing (criterion 17); a payload of the wrong shape is dropped whole, and within one
  every field is parsed to the expected type or dropped alone (criterion 21, phase 3a); a payload
  that does not parse is counted and ignored (criterion 17; criteria 21 and 29 for phases 3a
  to 5). A Zigbee2MQTT device-list entry with a malformed address or name creates nothing
  (criterion 31).
* **Values reach publish topics**: an ID outside the transport's namespaces or `id_pattern` is
  refused, topics are built only from checked identifiers, and a topic holding `+`, `#` or an
  empty segment is never published (criterion 17; criterion 29 for phases 4 and 5).
* **Device creation**: a gateway can invent IDs; each transport's device cap bounds how many
  devices it can create (criterion 17), and a generic device's properties are bounded at 64
  (criterion 52). Generic devices are never unlisted, so devices a leaked `generic` password
  creates keep their places in the cap until an admin can forget them
  ([#205](https://github.com/sjlxndr/sensable/issues/205)).
* **Meta messages** (phase 3a) set specs that change how values are read and which properties are
  settable. Only the `generic` user, and with `dev` on the simulator, may publish them, and
  Sensable's user may not (criterion 22); an override always wins over them. They are shown to every
  user, so each field is typed and bounded by the same checks as an override's, and anything else
  makes the whole meta invalid (criterion 45).
* **The broker on the network** (phase 3a, ADR-0036): with `compose.generic-lan.yaml` loaded, anyone
  on the network can reach Mosquitto. Anonymous login stays refused (criterion 49) and every user
  stays held to its ACL (criterion 22). The `generic` user's password crosses the network
  unencrypted, so someone who captures it can fake generic devices' readings and descriptions, up to
  the device cap, and read the `set` commands sent to them, and nothing else. Nothing bounds the
  rate at which they publish, so they can also fill the database with readings; that is accepted,
  since the overlay is for a network the owner trusts. The overlay is off by default (criterion 49).
* **Names** (phase 3a): a generic device can take another device's name. The name then refers to
  neither, by the existing shared-name rule, so a name-based reference to the other device stops
  resolving; references by ID are unaffected (criterion 47).
* **Namespaces**: a transport cannot claim a namespace it does not declare (criterion 17).
  Transports that declare the same namespace (ChirpStack and TTN, `lora`) can each report a
  device in it, which then belongs to whichever reported last.
* **Credentials**: each transport's password or API key is read from a file, never from `.env` or
  the site config, and never logged (criterion 18); from phase 2c the files the app reads are
  under `secrets/transports/`, the whole directory mounted read-only into the app, while
  Mosquitto's other users' passwords stay outside it. Phase 2c adds no boundary: `.env` is the
  owner's input. It keeps the Zigbee2MQTT route admin-only and `sensable`'s ACL as narrow as now
  (criterion 42).
  A TTN API key should be scoped to the application's traffic; the setup notes say so.
* **Writes** remain behind device control and the operator role, and overrides behind the admin role
  (phase 2b). Marking a property settable does not bypass device control (criterion 15). An
  override's fields are admin input shown to every user: each is checked for type and bounded in
  length and count, and anything else is a 422, each with its own test (criterion 38). The generic
  transport's meta fields are bounded by the same checks, `null` reading as left out (phase 3a,
  criterion 45; [#215](https://github.com/sjlxndr/sensable/issues/215)). `below` also gives every
  user the lower layers' value of each field an override names, which the resolved spec no longer
  shows: the transport's description or an inferred spec, the same kind of value it shows for every
  other field, and the page renders it as text. The typed form submits only through the same checks.
* **TLS**: a `mqtts://` URL is verified against the system's trust store; there is no option to
  skip verification (criterion 18).

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so nothing is filed for CI.

## Assumptions

* The rename runs first, as phase 0 (conflict 1).
* The generic namespace is `generic`, its IDs are limited to 48 characters, and its default base
  topic is `sensable`.
* `SENSABLE_TRANSPORTS` lists the enabled transports and `COMPOSE_PROFILES` the containers, kept
  separate so the simulator can stand in for Zigbee2MQTT (conflict 5).
* An override is merged field by field, not as a whole spec.
* Writes to delayed-write devices are sent once (conflict 4), and use the existing
  `remote_limit` (24 h).
* LoRaWAN DevEUIs are stored in lower case.
* ChirpStack and TTN each take one application ID, and one fPort for downlinks, from settings.
* ChirpStack runs with its default topic templates and JSON encoding.
* Each transport may create at most 500 devices by default, and a message may be at most 64 KiB
  unless the transport's `size_limits` allow more for its topic.
* Transport credentials live in `secrets/transports/`, mounted as one directory; the two
  bundled-broker transports share Mosquitto user `sensable`.
* Mosquitto keeps running in every stack; only Zigbee2MQTT's container is profiled.
* The TimescaleDB role and database names are settings, so an existing install keeps `zbui`.
* A device whose transport is not enabled keeps its history and refuses writes with 409, which
  replaces today's 404 from `RemoteSettings.request`; its pending settings end at the next
  60 s sweep.
* Remove keeps today's gate order: the admin role, then `features.pairing`, then the device
  lookup, then the 409s.
* `SENSABLE_TRANSPORTS` is empty when unset, and the `zigbee` profile without the `zigbee2mqtt`
  transport is refused.
* Rename, remove and the raw-message view keep their core routes and answer 409 where the
  transport lacks the flag; only Zigbee2MQTT-only routes move.
* Accepted ADRs and implemented specs keep saying zbui, and history (`audit_log.detail`,
  `alert_events.body`) keeps bare IEEE addresses.
* `friendly_name` stays the API's name for a device's transport-side name.
* The simulator package becomes `sensable_sim`.
* Code may cite a record by its path under `docs/` (`docs/specs/users-in-zbui.md`), and the scan
  of criterion 1 skips such a path, since records keep their file names.
* The GitHub repo is renamed before phase 0 merges: the local suite fetches `main` from
  `sjlxndr/sensable`, and GitHub redirects the old name for what is already on `main`.
* The living documents under `docs/` are `architecture.md`, `exposure.md`, `hardware-day.md`,
  `local-tls.md`, `idp/` and `plans/configurability.md`.
* The display name is "Sensable" wherever the UI or the docs name the software, and `sensable`
  wherever it is an identifier: the CLI, package, image, MQTT user, audit actor and CSRF value.
* Phase 1's migration prefixes a JSON reference or an audit target's device half only when it
  matches a Zigbee2MQTT ID, so a friendly name a panel kept from the file stays a name.
* On TimescaleDB, the migration decompresses each compressed `readings` chunk, rewrites it and
  compresses it again, leaving compression as it found it.
* `Registry.get` refuses a friendly name two devices share for every caller, the API's included;
  topic messages keep going to the device last listed under the name.
* A friendly name counts as shared when any two devices Sensable keeps have it, a removed one
  included, so a name reused for a replacement device resolves only by ID: config entries, alert
  rules and panel references that use the name then apply to neither device, and the start-up
  log names them.
* Phase 1 trusts Zigbee2MQTT's `bridge/devices` as Sensable already did; refusing an
  `ieee_address` of the wrong shape is #209.
* The startup log of unresolved config references covers only sections the file still sets.
* The pairing event's `ieee_address` becomes `device`, holding the namespaced ID.
* Phase 2 ships as three pull requests, 2a, 2b and 2c (the owner, 2026-12-08), and the core's
  tests move off Zigbee2MQTT feeds onto the throwaway transport (the owner, 2026-12-08).
* Phase 3 ships as two pull requests, 3a (the generic transport) and 3b (writes to
  delayed-write devices) (the owner, 2026-12-19).
* Generic gateways reach the broker through an opt-in plain MQTT listener, with TLS deferred
  (the owner, 2026-12-19). It is an overlay rather than a port with a loopback default, as
  Zigbee2MQTT's frontend has, because Mosquitto runs in every stack: a default would take host
  port 1883 on every install.
* A meta entry must name its `type`: a self-described spec replaces inference for its property, so
  it has no lower layer to take a type from.
* A meta field given as `null` reads as left out, rather than as an override's "none", since a
  self-description is the lowest layer that describes.
* An empty `meta` payload clears the self-description, because that is how a retained message is
  deleted.
* `power_source` takes `battery` or `mains`: `DeviceInfo.battery_powered` reads only `battery`,
  and the device page shows the value as given.
* A generic name equal to another device's is not refused: the existing shared-name rule already
  makes it refer to neither, and refusing it would let the first device to claim a name keep it.
* The simulator publishes its generic devices whether or not the transport is enabled, and the
  broker refuses them when it is not.
* A generic base topic overlapping Zigbee2MQTT's is not refused: both come from the owner's
  `.env`, and a transport's setup hook sees only its own keys.
* An empty `meta` for a device Sensable does not know creates nothing: there is no
  self-description to clear, and creating a device from a message that says nothing would list
  any ID a publisher names (phase 3a).
* A non-finite number in a `state` object is dropped as a non-scalar is, since no reading or
  rule can use it; `null` is kept, as a JSON scalar (phase 3a).
* The 64-property bound takes new keys in the object's order until the held state is full
  (phase 3a).
* Criterion 22's ACL test runs in `tests/ci/test_compose_generic_lan.py` on real Docker, against
  the ACL setup writes and the pinned broker, rather than in the e2e run, whose stack loads no
  overlay, so no client on the host reaches its broker; it is the same broker and the same ACL
  (phase 3a).
* `BASE_TOPIC` and `BROKER_PASSWORD_FILE` move from Zigbee2MQTT's setup into
  `sensable.transports`, since the generic setup checks the same pattern and passes the same path
  (phase 3a).
* The simulator's generic devices are `shed`, `cellar` and `tank`, as Phase 3 lists, and `tank`
  ignores a `set` outside 10 to 3600 or not a number (phase 3a).
* The generic setup's note of the password file prints on every setup run, so the path is
  in front of the owner whenever setup runs (phase 3a).
* `PropertyOverrideIn` moves to `properties.py` with no copy left in `api/schemas.py`; the API
  imports it from there, so its name in `docs/api/openapi.json` is unchanged (phase 3a).
* A retained `state` is a republish only when it carries nothing Sensable does not already hold.
  The retain flag, which `parse` gains, is what tells a replay from an unchanged reading sent
  again, which is news; the comparison is what keeps a value published while Sensable was down.
* `build(plugin, settings, core)` hands a transport the registry and the storage rather than a
  read-only device view, and `health()` and `provisional(id)` are as the contract table says. Each
  connection applies its messages one at a time, so `parse` reads device state from the registry
  without its lock.
* `GET /api/v1/site` answers `transports`, one entry per enabled transport: `kind`, `title`,
  `experimental`, `capabilities` and its `health()`. The `transport` live event carries one such
  entry, and replaces the `bridge` event. A `/site` read keeps an entry a `transport` event brought
  while the read was in flight ([reads-and-live-events.md](reads-and-live-events.md)).
* A message's limit is 64 KiB unless the transport's `size_limits` raise it for that topic;
  Zigbee2MQTT's retained device list and definitions take up to 8 MiB: on the owner's install
  (Zigbee2MQTT 2.14.3, 12 devices) `bridge/definitions` measured 244 KB and `bridge/devices` 70 KB.
* `sensable_mqtt_messages_total` loses its `invalid` kind: a message `parse` cannot read is counted
  once, in `sensable_transport_dropped_total` with the reason `parse`.
* `DeviceOut` gains `transport`, the owning transport's kind; the web reads that transport's
  entry in `transports` for its flags, and finds none for a transport that is not enabled.
* `/readyz`'s `checks.mqtt` is true when every enabled transport is connected, and true with none
  enabled. The "Not connected to the MQTT broker" banner becomes "<title> is disconnected", per
  transport.
* `CommandOut` loses `topic`, which named a Zigbee2MQTT topic; `payload` stays.
* `sensable_mqtt_messages_total` gains a `transport` label. Dropped events and messages are
  counted in `sensable_transport_dropped_total`, labeled by transport and reason (`namespace`,
  `pattern`, `foreign`, `cap`, `size`, `parse`).
* The `catalog` live event stays, published once per message that yielded a `DeviceSeen` or a
  `DeviceList`.
* For a transport with `complete_list`, a device is listed (`in_catalog`) by a `DeviceSeen` and
  unlisted by a `DeviceList` that leaves it out; reports and availability changes never list it,
  as for Zigbee2MQTT today. For a transport without `complete_list`, any event naming a device
  lists it. A device with a provisional ID is never listed. A device is removed when it is
  unlisted and its ID is not provisional.
* A device belongs to the transport that last sent an event for it: `devices.transport` is
  written on every event, not only when the row is made.
* Transports are found like panel kinds: `create_app(..., transports=...)` takes them, discovery's
  when None. `SENSABLE_TRANSPORTS` is a comma-separated list in `.env` and a JSON array in
  `data/app.env`, as env-passthrough.md's rule 4 has for lists. An unknown name fails at startup,
  not in the settings model, so setup does not refuse it until 2c. Tests enable the throwaway
  transports by passing them and naming them in the settings.
* The web finds a transport's code with `import.meta.glob('./transports/*/index.ts')`. A transport
  fills slots the core renders: a section of the Devices page (Zigbee2MQTT's pairing card), a
  section of the device page for admins (maintenance), and the device page's raw-message view.
  The feature switch for pairing shows only while a transport with `pairing` is enabled.
* `WriteFailed` names a remote-settings request in 2a; delayed-write commands, and the
  `remote_settings.kind` column, arrive with the first transport that has delayed writes.
* A device that is not listed keeps today's answers: rename 409 ("device is not in Zigbee2MQTT's
  device list"), re-interview and reconfigure 409 ("the device is not in Zigbee2MQTT's device
  list"), remove 404, and remote settings 404. The new 409s come before the listed check, in the
  order [Zigbee2MQTT-only features](#zigbee2mqtt-only-features) gives.
* Audit actions keep their names (`bridge.permit_join`, `device.remove`, `device.rename`,
  `device.interview`, `device.configure`), and the `pairing` and `maintenance` live events keep
  theirs.
* In 2a the Zigbee2MQTT transport reads today's environment names; 2c renames them, so each pull
  request has one cutover step.
* `provisional` and `router` are on a transport's export, not the running transport: stored devices
  load before any transport runs, and routes mount when the app is made, for enabled transports
  only. `size_limits()` is the running transport's, since Zigbee2MQTT's depends on its base topic.
* `make openapi` documents every installed transport's routes, so `docs/api/openapi.json` keeps
  Zigbee2MQTT's.
* A dropped message or event is logged with the transport, the topic or device, and the reason in
  the message text, not only in the record's fields.
* `tests/test_transports.py` joins the TimescaleDB run: it exercises the storage of listing and
  ownership.
* The web's `main.ts` alone imports the transport registry and hands its modules to
  `app.start`; core components read them from the app state, so core code and tests import
  nothing from `web/src/transports/`, and core tests set the modules directly.
* A transport's live events are handled only while it is enabled. Rename, remove, the raw-message
  view, command controls and a transport's admin section show only when the device's transport
  has the matching capability; the Features page hides the pairing switch when no enabled
  transport can pair, and the firmware updates switch when none has `firmware`.
* The device page names the device's transport by title, labeled experimental when flagged, or by
  kind with "not enabled" when it is not, since the web has no title for a transport that is not
  enabled. Zigbee2MQTT's pairing card offers only its own routers to join through.
* Within a Zigbee2MQTT bridge message, a `bridge/devices` entry that is not an object or holds a
  field of the wrong type is refused and logged while the others are read, a `bridge/info` field
  of the wrong shape reads as absent, and a `bridge/state` other than `online` or `offline` reads as
  unknown; criterion 31's checks are the first of these.
* Core answers and log lines name no transport: the location, device-settings and alert-settings
  routes answer 409 "device is not in its transport's device list" for a device not listed, while
  the transport's own answers above keep naming Zigbee2MQTT.
* An override's `PUT` replaces the whole override, and `null` overrides a field to none; leaving a
  field out is how it falls back to the layer below (phase 2b).
* Overrides apply only to properties the device has, never derived ones, and the live event they
  publish is `catalog`, which makes every page read the devices again (and its panels, needlessly
  but harmlessly).
* An override cannot create a property; that waits for phase 4, where LoRaWAN downlink-only
  settings need it (#214).
* Derived properties are computed beneath the override, so relabeling a unit cannot remove them.
* An override's label is bounded at 60 characters like the device label; 16 for a unit and 64 for
  an enum value and the number of values are generous for any real device.
* Editing an override needs the device in its transport's device list, like the device page's
  other admin forms, so a provisional device's override is never stranded when it is taken over.
* `value_on` and `value_off` refuse an empty string, as an enum value does (phase 2b).
* `value_min`, `value_max` and `value_step` take only JSON numbers. A number in an override,
  there or in `value_on`, `value_off` or `values`, is stored as given when it is an integer within
  ±2^53, the range a JavaScript number holds exactly; a larger integer is stored as a float, and
  one too large for a float is a 422, as a non-finite number is (phase 2b).
* The override form's type control starts from the JSON type of the value it opens with, rather
  than guessing from the text typed (#220).
* A Number on the override form that is not a finite number is refused in the form, because sent
  as text the API would accept it as a string for `value_on`, `value_off` or `values` (#220).
* `below` gives only the fields the override names: every other field's inherited value is
  already the resolved one (#221).
* Setup generates a new `secrets/transports/mosquitto.txt` rather than moving
  `secrets/mqtt_sensable.txt`; it rehashes the `sensable` user, and the cutover says to delete the
  old file (phase 2c).
* The Zigbee2MQTT certificate name stays in the local CA's names whenever the transport is enabled,
  route or not, so an enabled install keeps its CA (phase 2c).
* `pair` reads `data/app.env` rather than the running app's environment, so it names no app
  service (phase 2c).
* #150 belongs to phase 2c, not to the blue/green standup (#223), by the owner's choice
  (2026-12-09), since 2c rewrites the same lines of `./sensable`. Whichever of the two merges
  second rebases its `./sensable` changes onto the other.
* `./sensable up` runs setup before Compose, so the Pomerium base has its new shape before the
  renderer reads it; the old renderer, if running, fails on the new base and restarts on its old
  image until the same `up` recreates it, which leaves Pomerium's config as it was meanwhile
  (phase 2c).
* `SENSABLE_UID` and `SENSABLE_GID` stay known keys, since Compose interpolates them, though
  `./sensable` sets them itself (phase 2c).
* Setup refuses unknown `SENSABLE_*` keys rather than ignoring them, so a key left under its old
  name fails setup naming it, by the owner's choice (2026-12-09); the error does not name the new
  key, which the CHANGELOG's cutover lists (phase 2c).
* A hook's `plan` reading a key outside its `keys` raises `KeyError`, a defect in the transport
  rather than in `.env`, so it is not reported as a setup error (phase 2c).
* The ACL lists each enabled transport's own users first, then `sensable`, `healthcheck` and
  `simulator`, so an install with Zigbee2MQTT enabled gets the same file as before (phase 2c).
* `SENSABLE_ZIGBEE2MQTT_SERIAL_PORT` is read by Compose only, as `SENSABLE_ZIGBEE_SERIAL_PORT`
  was: setup's configuration always names the container's `/dev/zigbee` (phase 2c).
* `sensable setup --check` ends with `check ok` and the site's URL, not the counts `check-config`
  printed (phase 2c).
