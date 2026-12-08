# Spec: Sensable, with radios as transport plug-ins

Status: proposed.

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
  phase from here, one pull request per phase.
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
5. **"A Compose profile per transport" meets transports with no container.** Only Zigbee2MQTT
   has a container of its own; generic needs only the bundled Mosquitto, and ChirpStack and TTN
   connect to brokers outside the stack. The profile names are the transport kinds, and
   `COMPOSE_PROFILES` is the single list of enabled transports, passed to the app as well; a
   profile with no service is accepted by Compose (Docker Compose 2.40.3 on the owner's host,
   `docker compose config` with an unused profile name exits 0).
6. **Namespaced IDs meet the 64-character `device_id` columns.** `zigbee:` plus an IEEE address
   is 25 characters and `lora:` plus a DevEUI is 21. The generic transport's own device IDs are
   limited to 48 characters so the namespaced ID fits.
7. **"No careful upgrade path" meets data the owner keeps.** No code reads an old name or an old
   ID, but the owner's readings, settings and history must survive. The database is rewritten by
   one Alembic migration; files the app never writes (`config/sensable.yaml`, `.env`) are edited
   by hand, by the cutover steps of the phase that changes them (phases 0, 1 and 2), and
   anything still naming a bare IEEE address fails `check` with the fix in the message.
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
| `experimental` | True for ChirpStack and TTN until tested on hardware |
| `capabilities` | A set of flags, below |
| `settings_model` | A pydantic settings model read from the environment with the prefix `SENSABLE_<KIND>_` (its broker URL, user, password file, topics and anything else it needs) |
| `build(settings, core)` | Returns the running transport, given its settings and the core's read-only device view |
| `setup` | Optional: run by `./sensable setup` when the transport is enabled; writes the transport's own files (Zigbee2MQTT's `configuration.yaml`) and names the Mosquitto users and ACL lines it needs |

The running transport provides:

| Method | Contract |
|---|---|
| `subscriptions()` | The MQTT topic filters to subscribe to, with their QoS |
| `parse(topic, payload, now)` | The neutral events the message means, in order; an empty list for a message it ignores. Performs no I/O |
| `write(device, values)` | Publishes a command or settings change, `{property: value}`. Raises `RuntimeError` when it cannot be sent now |
| `confirms(device, key, value, report)` | Whether a report carries a written value (ADR-0026's rule, unchanged) |
| `delayed(device)` | Whether this device takes writes late |
| `health()` | The transport's own status for the UI: connected, upstream state (`online`, `offline` or unknown) and a few labeled facts (Zigbee2MQTT: version, coordinator, channel) |
| `router()` | Optional: a FastAPI router mounted under `/api/v1/transports/<kind>/`, for features only this transport has |

Capability flags:

| Flag | Meaning | zigbee2mqtt | generic | chirpstack | ttn |
|---|---|---|---|---|---|
| `complete_list` | Publishes its whole device list; a device missing from it is marked removed | yes | no | no | no |
| `pairing` | Permit join and the join progress card | yes | no | no | no |
| `rename` | Renames the device at the radio (ADR-0016) | yes | no | no | no |
| `remove` | Removes the device at the radio | yes | no | no | no |
| `maintenance` | Re-interview and reconfigure (ADR-0022) | yes | no | no | no |
| `raw_messages` | The device page's raw-message view | yes | no | no | no |
| `commands` | `write` for commands | yes | yes | yes | yes |
| `settings` | `write` for settings | yes | yes | yes | yes |

A device without `rename` keeps its Sensable label (ADR-0024) as its only name to change.

Neutral events, all naming the namespaced device ID:

| Event | Carries | The core then |
|---|---|---|
| `DeviceSeen` | name, model, vendor, description, power source, role, its self-described specs or none, and optionally the ID of a provisional device it replaces | creates or updates the device, owned by this transport; a replaced provisional device's state and last seen move to it and the provisional one is deleted (Zigbee2MQTT's `unknown-<hash>` placeholders, which `Registry.apply_catalog` and `Storage.sync_catalog` handle today) |
| `DeviceList` | every ID the transport knows (`complete_list` only) | marks the transport's other devices removed |
| `Report` | the values, the raw payload, and whether it is a republish | does what `Ingest._state` does now: derived values, readings, alerts, rules, write confirmation |
| `Availability` | `online` or `offline` | does what `Ingest._availability` does now |
| `Health` | a change in `health()` | publishes the `transport` live event |

A report for an ID the core does not know creates the device first, so that the first report is
enough for it to appear. A device belongs to the transport that last sent an event for it, which
keeps its history when a LoRaWAN device moves from one network server to the other.

### Connections

Each enabled transport gets one MQTT client, run by the core: the reconnect loop now in
`Ingest.run`, with the transport's URL (`mqtt://` or `mqtts://`), user, password file and a
client ID of `sensable-<kind>`. Messages are handed to that transport's `parse`; the core applies
the events in order. A transport whose broker is down shows as disconnected on the Settings page;
the others carry on.

A transport is enabled when its kind is in `COMPOSE_PROFILES`, which Compose also passes to the
app as `SENSABLE_TRANSPORTS`. The list also carries the stack's other profiles (`dev`,
`timescale`, `tunnel`, and the e2e runs' own), so a name that is not an installed transport is
ignored; `check` prints the transports it found enabled, and the Settings page lists them.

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
form that shows which layer each field came from.

### Writes to delayed-write devices

For a device where `delayed(device)` is true:

* A command (`POST /api/v1/devices/{id}/commands`) is stored and tracked by the remote-settings
  machinery (`app/src/sensable/remote/`), in the same table, which gains a `kind` column
  (`setting` or `command`). It answers 202 with the request, as a settings change does now.
* It is sent once. A report carrying the value ends it `applied`; past `remote_limit` (24 h by
  default) it ends `not_confirmed`; a newer request for the same property ends it `replaced`.
* Settings changes to such a device follow the same rule: sent once, never resent.
* A transport that learns a downlink failed (TTN's `down/failed`) ends the request `failed`.
* The device page shows a pending command the way it shows a pending setting.
* A rule ([automations.md](automations.md)) may not name a property of a delayed-write device as
  its output: the rule form does not offer it, and the API refuses it with 422.

Commands to every other device keep ADR-0023's in-memory tracking, unchanged.

### Zigbee2MQTT-only features

These move into `app/src/sensable/transports/zigbee2mqtt/` and `web/src/transports/zigbee2mqtt/`,
behind the flags above, with their routes under `/api/v1/transports/zigbee2mqtt/`:

* pairing: permit join, the pairing card and its live `pairing` event, the `pairing` feature flag's
  effect, and `./sensable pair`;
* remove and rename through the bridge (ADR-0015, ADR-0016);
* re-interview and reconfigure, and their tracking (ADR-0022, ADR-0023 phase 2);
* the raw-message view;
* the Pomerium route to the Zigbee2MQTT frontend (`SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`) and its
  local CA name;
* the bridge's version, coordinator and channel on the Settings page, and the "Zigbee2MQTT is
  offline" banner, which becomes "<title> is offline" for any transport whose `health()` says so.

With the `zigbee2mqtt` transport not enabled, none of these appear, setup writes no Zigbee2MQTT
config and checks no coordinator, and the Zigbee2MQTT container is not started.

### The generic JSON schema

Published on the bundled Mosquitto, under `SENSABLE_GENERIC_BASE_TOPIC` (default `sensable`). A
device ID is the topic segment `<id>`, 1 to 48 characters from `A-Z a-z 0-9 _ -`; the device's
Sensable ID is `generic:<id>`. A message on any other topic under the base, or with an ID outside
that pattern, is ignored and counted as `invalid`.

| Topic | Direction | Payload |
|---|---|---|
| `<base>/<id>/state` | gateway to Sensable | A JSON object of property to value, like a Zigbee2MQTT state message |
| `<base>/<id>/availability` | gateway to Sensable | `online` or `offline`, plain text (ESPHome's and Tasmota's last-will style) |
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
is ignored, logged naming the device, and the device's last good self-description stays. With no
meta, the device's specs come from inference and overrides. The schema is published as a
document of its own, `docs/transports/generic.md`, with an ESPHome and a Tasmota example.

Setup adds a Mosquitto user `generic` (password in `secrets/mqtt_generic.txt`) that may publish
`<base>/+/state`, `<base>/+/availability` and `<base>/+/meta` and subscribe to `<base>/+/set`;
Sensable's own user gets the reverse.

### Phase 0: the rename

The table in ADR-0028 lists the names; criterion 1 finds any it misses. Living documents are
renamed; accepted ADRs and implemented specs keep their text and file names.

Cutover on the owner's instance, written into the CHANGELOG entry and run once:

1. Stop the stack (`./zbui down`), and take a backup (`./zbui backup`).
2. Pull the release; rename `config/zbui.yaml` to `config/sensable.yaml`, `data/app/zbui.db`
   (the host path of the container's `/data/zbui.db`) to `data/app/sensable.db` if SQLite is in
   use, each `ZBUI_` key in `.env` to `SENSABLE_`, and each `ZBSIM_` key to `SENSABLE_SIM_`.
   With `SENSABLE_TLS=proxy` and no `SENSABLE_PROXY_NETWORK`, the shared network's default name
   becomes `sensable-proxy`: attach the host's reverse proxy to it, or set the variable to
   `zbui-proxy`.
3. Rename the GitHub repo to `sjlxndr/sensable` and update the primary checkout's remote.
4. `./sensable up`: setup writes the new MQTT secret, the Mosquitto files and `data/app.env`.

### Phase 1: namespaced IDs and the migration

* One Alembic migration prefixes every stored device ID with `zigbee:`, including Zigbee2MQTT's
  `unknown-<hash>` placeholders: `devices.id`, every `device_id` and `sensor_id` column, the
  `<rule_id>|<device_id>` keys in `alert_state`, device IDs inside stored JSON (panel settings,
  alert rule specs, device settings, designations, audit targets), and any other place the
  phase's research finds by searching the tree for each table and JSON field that holds a device
  ID. The migration may name the historical kinds whose settings hold device IDs, as the
  migrations already do.
* It runs on SQLite and TimescaleDB; on TimescaleDB, readings in compressed chunks are rewritten
  too.
* The registry, ingest and the Zigbee2MQTT code produce `zigbee:<ieee>` IDs.
* A device ID in `config/sensable.yaml` (device keys, panel and rule `device` fields) is a
  friendly name or a namespaced ID. A bare IEEE address fails `check` and startup, naming the
  line and the namespaced form to use.
* The web app encodes device IDs in every URL it builds.
* Cutover, in the CHANGELOG entry: every bare IEEE address in `config/sensable.yaml` becomes
  `zigbee:<address>`; `check` lists each one.

### Phase 2: Zigbee2MQTT behind the interface

No behavior change for a Zigbee2MQTT install: the same devices, readings, alerts, commands,
settings, pairing, maintenance and pages, now through the contract above.

* The contract, the events, discovery of `sensable.transports`, the per-transport connection and
  `SENSABLE_TRANSPORTS` land in the core.
* Ingest, the catalog parser, republish detection, the bridge requests, pairing, rename,
  maintenance and the raw-message view move into the `zigbee2mqtt` folder.
* ADR-0026's `Transport` protocol is replaced by this contract; `RemoteSettings` asks the device's
  transport.
* The core's tests use a throwaway transport in `app/tests/transports/`, and `.github/kind-removal`
  also deletes every transport folder.
* Compose: the Zigbee2MQTT profile is renamed `zigbee2mqtt`; Mosquitto runs under the
  `zigbee2mqtt`, `generic` and `dev` profiles; the app's dependency on Mosquitto becomes
  `required: false`, since Compose otherwise refuses a project whose dependency is profiled out.
  Setup renders Zigbee2MQTT's config and checks its channel and adapter only with `zigbee2mqtt`
  enabled.
* Property overrides land here, since they need only the core.
* Zigbee2MQTT's environment keys move under its prefix: `SENSABLE_MQTT_*`, `SENSABLE_Z2M_*`,
  `SENSABLE_ZIGBEE_*` and `SENSABLE_SERIAL_GID` become `SENSABLE_ZIGBEE2MQTT_*`
  (`SENSABLE_ZIGBEE2MQTT_CHANNEL`, `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`, and so on).
* Cutover, in the CHANGELOG entry: in `.env`, `COMPOSE_PROFILES=zigbee` becomes `zigbee2mqtt`,
  and the keys above are renamed.

### Phase 3: the generic JSON transport and the simulator

The schema above, the `generic` Mosquitto user, and the simulator publishing a handful of
generic devices (one with meta, one without, one with a settable property) alongside its
Zigbee2MQTT ones under the `dev` profile.

### Phase 4: ChirpStack

Experimental. Against ChirpStack v4's MQTT integration with JSON encoding (`json=true` under
`[integration.mqtt]`) and its default topic templates:

* Subscribes to `application/<application id>/device/+/event/+`, for the application ID in
  `SENSABLE_CHIRPSTACK_APPLICATION_ID`.
* `up`: `DeviceSeen` from `deviceInfo` (`devEui` as `lora:<deveui>` in lower case, `deviceName`
  as the name, `deviceProfileName` as the model, kept for profiles later), then a `Report` of the
  decoded payload. An uplink with no decoded payload (no codec on the device profile) still
  updates last seen and stores the raw message, and yields no values.
* `status`: a `Report` of `batteryLevel` as `battery` (%) and `margin` as `link_margin`
  (diagnostic).
* `join`: `DeviceSeen`.
* `write`: publishes to `application/<application id>/device/<deveui>/command/down`
  `{"devEui": ..., "confirmed": false, "fPort": <SENSABLE_CHIRPSTACK_FPORT>, "object": {...}}`,
  relying on the device profile's codec to encode it.
* Every ChirpStack device is a delayed-write device (class A); classes B and C are deferred.
* A Protobuf payload fails to parse, is counted `invalid`, and is logged once per connection
  with the fix (`json=true`).
* Before writing the parser, the phase confirms the uplink's decoded-payload field (`object`) and
  frame counter against ChirpStack's `integration.proto`: the events page's uplink example shows
  neither.
* Fixtures from the documented examples, and a simulator mode publishing them to the bundled
  Mosquitto.

### Phase 5: The Things Network

Experimental. Against The Things Stack's MQTT server:

* `SENSABLE_TTN_MQTT_URL` (the cluster's address from the TTN console),
  `SENSABLE_TTN_APPLICATION_ID`, `SENSABLE_TTN_TENANT` (default `ttn`) and
  `SENSABLE_TTN_API_KEY_FILE`. The user name is `<application id>@<tenant>`. QoS 0 only, which is
  all The Things Stack's MQTT server supports.
* Subscribes to `v3/<application id>@<tenant>/devices/+/up`, `/join` and `/down/failed`.
* `up`: `DeviceSeen` from `end_device_ids` (`dev_eui` as `lora:<deveui>` in lower case,
  `device_id` as the name) and `uplink_message.version_ids` (`brand_id` as vendor, `model_id` as
  model, kept for profiles later), then a `Report` of `uplink_message.decoded_payload`. An uplink
  without `dev_eui` is ignored and counted `invalid`.
* `write`: publishes to `.../devices/<device_id>/down/push`
  `{"downlinks": [{"f_port": <SENSABLE_TTN_FPORT>, "decoded_payload": {...}, "priority": "NORMAL",
  "confirmed": false}]}`, relying on the device's payload formatter to encode it.
* `down/failed` ends the device's pending write `failed`.
* Every TTN device is a delayed-write device. TTN's fair use policy on its community network
  limits each device to 10 downlinks a day ("the downlink messages to 10 messages per day (24
  hours) per node", thethingsnetwork.org's duty-cycle page), which is the second reason writes
  are never resent.
* Fixtures from the documented examples, and a simulator mode publishing them to the bundled
  Mosquitto.

## Scope

### In scope

Each phase is its own pull request, and is done when its criteria pass.

**Phase 0**

1. No file that `git ls-files` lists outside `docs/` and `CHANGELOG.md`, other than the test
   that asserts this, names zbui, `ZBUI_` or zbsim in its path or its content (a textual
   property). Under `docs/`, the living documents are renamed by hand and checked at review,
   since records and this spec name the old names on purpose.
2. With no `app_name` stored, `GET /api/v1/site` answers "Sensable".
3. `./sensable up` on a fresh checkout brings the stack up; the local suite, `make e2e` and
   `make e2e-proxy` pass.
4. The CHANGELOG entry holds the cutover steps.

**Phase 1**

5. A migration test on SQLite and TimescaleDB starts from the previous revision with rows in
   every table and JSON field that holds a device ID, upgrades, and finds each one prefixed
   `zigbee:`, the alert keys and placeholders included.
6. After the upgrade, a device's readings, alerts, settings, panels, rules and remote settings
   are found under its new ID through the API.
7. A config naming a device by bare IEEE address fails `check` with a message naming
   `zigbee:<address>`, and the CHANGELOG entry holds the phase's cutover step.
8. A device page, chart and rule form work for a device whose ID contains a colon (vitest and
   e2e).

**Phase 2**

9. The whole existing suite passes unchanged except for moved imports and IDs.
10. A throwaway transport in the core's tests drives `DeviceSeen`, `DeviceList`, `Report` and
    `Availability` through the core, and the core's tests pass with every transport folder
    deleted.
11. With `COMPOSE_PROFILES` lacking `zigbee2mqtt`, setup writes no Zigbee2MQTT config, `up`
    starts no Zigbee2MQTT, and the UI shows no pairing, rename, remove, maintenance, raw-message
    view or Zigbee2MQTT status. The CHANGELOG entry holds the phase's cutover steps.
12. `check` and the Settings page name exactly the enabled transports, with other profile names
    in `COMPOSE_PROFILES` ignored.
13. An admin sets and clears a property override; the device's spec shows the override's fields
    and their layer, later reports are read with them, a non-admin gets 403, an invalid field gets
    422, and each change is audited.

**Phase 3**

14. A generic device appears on its first `state` message, with inferred specs; with a retained
    `meta`, with its described specs; an invalid `meta` leaves the last good one.
15. A command and a settings change to a generic device publish on `<base>/<id>/set` and are
    confirmed by a later `state`; with `delayed_writes: true` in its meta, they follow
    [Writes to delayed-write devices](#writes-to-delayed-write-devices).
16. An ID outside the pattern is ignored and counted.
17. Mosquitto's ACL refuses the `generic` user a publish to `<base>/x/set` and Sensable's user a
    publish to `<base>/x/state` (e2e).
18. The simulator's generic devices show on the dashboard in the dev stack.

**Phase 4 and phase 5** (each)

19. The documented uplink, status (ChirpStack), join and failed-downlink (TTN) fixtures produce
    the events above.
20. A command to a device is stored, sent once to the documented downlink topic and body,
    shown pending, confirmed by a later uplink carrying the value, and ended `not_confirmed` past
    the limit; no report resends it.
21. A rule cannot name the device's property as its output (422).
22. The transport is labeled experimental on the Settings page and the device page.
23. The simulator mode drives a device through the dev stack end to end.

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

### Deferred

* Per-model profiles, the second spec layer
  ([#200](https://github.com/sjlxndr/zbui/issues/200)).
* Showing raw messages for transports other than Zigbee2MQTT, conflict 2
  ([#201](https://github.com/sjlxndr/zbui/issues/201)).
* Removing the experimental label from ChirpStack and TTN, after a hardware test of each
  ([#202](https://github.com/sjlxndr/zbui/issues/202)).
* TTN `down/replace`, which would let a newer write replace a queued one at the network server
  ([#203](https://github.com/sjlxndr/zbui/issues/203)).

## Threat model

What crosses the boundary: payloads from devices, DIY gateways and network servers, including a
cloud service (TTN) run by a third party.

* **Device and gateway payloads** are controlled by whoever holds the radio or the gateway's
  credentials. They may be malformed, oversized, or claim any ID inside their transport's
  namespace. Every field is parsed to the expected type or dropped; an ID outside the transport's
  pattern is refused; a payload that does not parse is counted and ignored (criteria 16, 19).
* **Meta messages** set specs that change how values are read and which properties are settable.
  The `generic` Mosquitto user is the only one that may publish them (criterion 17), and an
  override always wins over them.
* **A transport cannot claim a namespace it does not declare**: the core refuses an event whose
  ID is outside the transport's declared namespaces. Transports that declare the same namespace
  (ChirpStack and TTN, `lora`) can each report a device in it, which then belongs to whichever
  reported last.
* **Credentials**: each transport's password or API key is read from a file under `secrets/`,
  never from `.env` or the site config, and never logged. A TTN API key should be scoped to the
  application's traffic; the setup notes say so.
* **Writes** remain behind device control and the operator role, and overrides behind the admin
  role. Marking a property settable does not bypass device control.
* **TLS**: a `mqtts://` URL is verified against the system's trust store; there is no option to
  skip verification.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so nothing is filed for CI.

## Assumptions

* The rename runs first, as phase 0 (conflict 1).
* The generic namespace is `generic`, its IDs are limited to 48 characters, and its default base
  topic is `sensable`.
* `COMPOSE_PROFILES` is the single list of enabled transports, passed to the app as
  `SENSABLE_TRANSPORTS` (conflict 5).
* A device belongs to the transport that last reported it.
* An override is merged field by field, not as a whole spec.
* Writes to delayed-write devices are sent once (conflict 4), and use the existing
  `remote_limit` (24 h).
* LoRaWAN DevEUIs are stored in lower case.
* ChirpStack and TTN each take one application ID, and one fPort for downlinks, from settings.
* ChirpStack runs with its default topic templates and JSON encoding.
* Accepted ADRs and implemented specs keep saying zbui.
* `friendly_name` stays the API's name for a device's transport-side name.
* The simulator package becomes `sensable_sim`.
