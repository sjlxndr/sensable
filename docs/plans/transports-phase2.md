# Plan: transports phase 2 (Zigbee2MQTT behind the interface)

Who reads it: whoever implements [phase 2 of transports.md](../specs/transports.md#phase-2-zigbee2mqtt-behind-the-interface), across sessions. What they do with it: find what moves where, which tests pin it, and the commit order. The spec stays the source of truth for behavior; where this plan and the spec disagree, the spec wins and this plan is corrected.

This is the research inventory taken on 2026-12-08 at `34bc111`, before any phase 2 code. Decisions made since are in the spec's Assumptions.

Superseded since it was taken, and settled in the spec:

* Phase 2 ships as three pull requests: 2a (the contract, the move, the tests' move, #208 to
  #210), 2b (property overrides) and 2c (setup, Compose, CLI, env renames, #150). The commit order
  in section 7 is 2a's up to its step 8, with step 9 being 2b and step 10 being 2c, except that
  `SENSABLE_TRANSPORTS`'s pass-through and `SENSABLE_TRANSPORTS=zigbee2mqtt` in `.env.example` and
  the e2e runners' `.env` move into 2a. Step 11 (web) is 2a's but for the override form, which is
  2b's; step 12 (docs and CHANGELOG) is split, each pull request carrying its own cutover step.
* The conflict between criteria 10 and 11 is settled as option (a).
* Criteria numbers here are the old ones: the spec's Phase 2a, 2b and 2c lists are current.
* `SENSABLE_TRANSPORTS` is comma-separated in `.env` and a JSON array in `data/app.env`.

All paths are relative to the worktree root `/home/sjlxndr/projects/zbui/.claude/worktrees/transports-p2` (branch `feature/transport-interface`, HEAD `34bc111`, tree clean). The work was read-only: nothing was written and no tests were run. Issues #150, #208, #209 and #210 were read with `gh issue view N -R sjlxndr/sensable`.

**Three findings need a decision before the plan is written:**

1. **Criteria 10 and 11 pull against each other.** About 29 test files (roughly 780 tests) drive the core by feeding Zigbee2MQTT topics. They do it through `feed()` in `app/tests/conftest.py`, which calls `svc.ingest.handle`, together with `bridge_devices()` / `fixtures/bridge_devices.json`. Criterion 11 needs those tests to pass with every transport folder deleted. Criterion 10 allows tests to change only for imports, IDs, moved routes and `transports`. Both cannot hold without rewriting core tests onto a throwaway transport, which is far more than "moved imports". See section 3.
2. **The web side has no contract.** The spec gives no web transport contract (slots, discovery), no shape for `transports` in `/site`, and no home for `permit_join` / `permit_join_end`.
3. **The contract's `core` argument is too thin.** It is "a read-only device view", but the Zigbee2MQTT transport also needs to publish to the bus, write audit entries, listen to feature changes, and publish arbitrary topics.

---

## 1. What moves into the zigbee2mqtt transport folder

Targets: `app/src/sensable/transports/zigbee2mqtt/` and `web/src/transports/zigbee2mqtt/`. Neither `transports` package exists yet.

### `app/src/sensable/ingest.py`: almost all of it is Zigbee2MQTT-specific

| Symbol | What it does | Where it goes |
|---|---|---|
| `MQTT_MESSAGES` (`sensable_mqtt_messages_total`, label `kind`: `invalid`, `ignored`, `catalog`, `availability`, `state`, `republished`) | Prometheus counter | Core (the refusal counts); spec says nothing about labels |
| `REQUEST_TIMEOUT` (30 s), `RENAME_TIMEOUT` (10 s), `_PAIRING_EVENTS`, `_IGNORED_SUFFIXES`, `_IGNORED_BRIDGE` | Constants | Transport |
| `is_republish`, `_json` | Republish detection (docs/specs/republished-state.md) | Transport parser; spec says `Report` carries "whether it is a republish" |
| `Ingest.__init__` | Owns `base` (from `settings.mqtt_base_topic`), `connected`, `client`, `request_timeout`, `rename_timeout`, `_pending`, `commands = CommandTracker(... lambda name, payload: self.publish_set(...))`, and the `remote` and `automations` back-references | Split between core and transport |
| `Ingest.handle` | Topic routing | Transport `parse` |
| `Ingest._bridge` | Handles `bridge/devices` (calls `parse_bridge_devices`, `registry.apply_catalog` and `storage.sync_catalog` under `registry.lock`, then publishes the `catalog` bus event); `bridge/state` and `bridge/info` (into `registry.bridge`); `bridge/response/*`; `bridge/event` | Transport parser yields `DeviceSeen` + `DeviceList` + `Health`; the core applies them |
| `Ingest._publish_bridge` | Publishes the **`bridge` live event** | Replaced by the `transport` event |
| `Ingest._response` | Matches bridge responses to futures | Transport |
| `Ingest._event` | Publishes the **`pairing` live event** (`device`, `friendly_name`, `status`, `supported`, `model`, `vendor`, `description`) | Transport, which needs bus access |
| `Ingest._availability` | `resolve_topic_name`, `storage.set_availability`, the `availability` bus event, `alerts.on_availability`, `automations.on_availability`, `remote.on_online` | Core `Availability` handler; the transport maps topic name to ID |
| `Ingest._state` | Under the lock: `is_republish`, `automations.before_report`, `commands.observe`, `derive`, `spec.to_value`, state merge. Then `remote.on_state`, `storage.record_state`, the `state` bus event, `alerts.on_values`, `automations.after_report` | Core `Report` handler |
| `Ingest.run` | aiomqtt reconnect loop. Uses `settings.read_secret(mqtt_password_file)`, `mqtt_host`, `mqtt_port`, `mqtt_username`, identifier `sensable-{mqtt_username}`, subscribes `f"{base}/#"` at QoS 1, backoff 1 to 60 s, logs `"mqtt connected"` with `extra={"host": ...}` | Core per-transport connection |
| `Ingest.publish_set` | Publishes `<base>/<friendly_name>/set` | Transport `write` |
| `Ingest.bridge_send`, `Ingest.bridge_request`, `Ingest._forget` | Bridge request/response with a transaction future | Transport |
| `_epoch_ms` | Converts `permit_join_end` | Transport |

**Who calls `Ingest` today:**

* `api/app.py` `build_services`, which also wires `ingest.remote` and `ingest.automations`. `create_app`'s lifespan starts `s.ingest.run()`, and `/readyz` reads `checks["mqtt"] = s.ingest.connected`.
* `api/routes.py`: `get_site` (`s.ingest.connected`), `rename_device` (`rename_timeout`, `bridge_request`), `command` (`s.ingest.base`, `publish_set`), `bridge_call` (`request_timeout`, `bridge_request`), `maintain` (`bridge_send`).
* `pairing.py` `PairingCloser` (`request_timeout`, `bridge_request`).
* `automations.py` `Automations` (`ingest.commands`, `ingest.client is None`, `ingest.publish_set`).
* Tests: conftest `feed`, plus direct `ingest.handle` / `ingest.client` in `test_commands`, `test_maintenance`, `test_pairing`, `test_rename`, `test_automations`, `test_remote_settings`, `panels/kinds/chart/tests/test_chart.py` and `designations/types/powered_appliance/tests/test_periods.py`.

### `app/src/sensable/catalog.py`

* **Becomes `properties.py`:** `PropertySpec` (with its `writable`, `diagnostic`, `to_value` and `as_dict` members), `DeviceInfo`, `infer_spec`, `DIAGNOSTIC`, `_num`. The constants `ACCESS_STATE`, `ACCESS_SET`, `ACCESS_GET` become `REPORTED`, `SETTABLE`, `GETTABLE`, and `DeviceInfo.ieee_address` becomes `DeviceInfo.id`.
* **Moves to the transport:** `flatten_exposes`, `parse_bridge_devices` (including its synthetic `linkquality` spec and its Coordinator handling), `ZIGBEE`, `ZIGBEE2MQTT`, `zigbee_id`, `ieee_of`, `placeholder_id` and `is_placeholder`.

Who imports it:

* **Core:** `registry.py` (`DeviceInfo`, `PropertySpec`, `ieee_of`, `infer_spec`, `is_placeholder`, `placeholder_id`, `zigbee_id`), `ingest.py`, `derived.py` (`ACCESS_STATE`, `PropertySpec`), `naming.py` (`ieee_of`), `device_settings.py` (`ACCESS_STATE`), `api/routes.py` (`ieee_of`), `storage/repo.py` (`ZIGBEE2MQTT`, `placeholder_id`, so core storage names the transport), `remote/zigbee2mqtt.py`.
* **Tests:** `test_catalog`, `test_derived`, `test_device_ids`, `test_rename`, `test_pairing`, `test_maintenance`, `test_commands`, `test_remote_settings`, `test_locations`, `test_device_settings`, `test_alert_settings`, `test_alert_device`, `test_alerts`, `test_automations`, `panels/kinds/chart/tests/test_chart.py` (`zigbee_id`) and `designations/types/powered_appliance/tests/test_applies.py` (`PropertySpec`).

### `app/src/sensable/registry.py`

* **`Registry.bridge`** (`{"state", "info"}`): written by `Ingest._bridge` and read by `get_site` and `PairingCloser.on_features`. It goes away; the transport's `health()` replaces it.
* **`Registry.apply_catalog`:** skips the Coordinator, builds `zigbee_id`, pops `placeholder_id(friendly_name)` and moves its state and `last_seen`, re-indexes by name, sets `in_catalog`, and returns storage rows. This becomes the core's `DeviceSeen` / `DeviceList` handling, generic over a "replaced provisional ID".
* **`Registry.resolve_topic_name`:** maps a name to a device, creating a placeholder when the name is unknown. It moves to the transport's own name-to-ID index; issue #210 lives here.
* **`Registry.load_rows`:** rebuilds `DeviceInfo(ieee_address=ieee_of(...))` (#210).
* **`Device.removed`:** `not in_catalog and not is_placeholder(id)`, which is Zigbee2MQTT-specific.

### `app/src/sensable/remote/`

* **`remote/__init__.py` `Transport` (Protocol):** `handles`, `settings`, `write`, `confirms`. Replaced by the contract.
* **`RemoteSettings`:** `transports: list[Transport]`, `transport(dev)` (the first that `handles`), `settings`, `is_setting`, `request` (raises `RemoteError(404, "device not found")` when no transport handles the device), `on_state`, `on_online`, `sweep` (cancels pending requests when `self.transport(dev) is None`), `_resend` (cancels when the key is no longer a setting).
* **`remote/zigbee2mqtt.py`:**
  * `TYPES` and `_setting_type(spec)` go to the core (the spec says "moved into the core unchanged").
  * `Zigbee2MQTT`:
    * `handles` (= `device.in_catalog`) and `settings` (builds `Setting`): their logic moves to the core.
    * `_value`: converts a boolean to `value_on` / `value_off`.
    * `write`: maps a binary bool to `value_on` / `value_off`, then publishes.
    * `confirms`: uses `TOLERANCE` and `value_step`.
* Callers: `api/app.py` (`[Zigbee2MQTT(ingest.publish_set)]`) and `app/tests/test_remote_settings.py`, which builds `Zigbee2MQTT(publish)` directly.

### `app/src/sensable/commands.py`

`CommandTracker(registry, bus, send, resend_after, max_sends)`:

* `send` is `(friendly_name, payload)`, and `_resend` calls `self.send(dev.friendly_name, {prop: value})`. It must become a write through the owning transport, `write(device, key, value)`.
* `matches`, `Intent`, `observe`, `asks_for` and `pending` stay core.
* It is built inside `Ingest.__init__`; `Services.commands` and `Automations.commands` take `ingest.commands`.

### `app/src/sensable/pairing.py`

* `PairingCloser.on_features` is a `Features` listener. It reads `registry.bridge["state"] == "offline"`, calls `ingest.bridge_request("permit_join", {"time": 0})`, and audits `("sensable", "bridge.permit_join", None, detail)` with `REASON`.
* It moves to the transport whole, and needs a features-listener hook from the core.

### `app/src/sensable/maintenance.py`

* `MaintenanceTracker`, `MaintenanceRequest`, `LIMIT` (600 s) and `KEEP_ENDED` publish the **`maintenance` live event**.
* All of it moves. `Services.maintenance` is closed in the lifespan.

### `app/src/sensable/naming.py`

* **Move:** `clean_name` (Zigbee2MQTT `validateFriendlyName` rules, the `bridge` prefix, the `/set` / `/get` / `/availability` suffixes, `MAX_SLASHES`) and `name_taken` (uses `ieee_of`).
* **Stay core:** `name_refs`, which lists config entries that name a device by friendly name and backs `GET /devices/{id}/name`.

### `app/src/sensable/api/routes.py`

| Route | Behavior today | Phase 2 |
|---|---|---|
| `GET /site` (`get_site`) | `bridge=BridgeOut(state, mqtt_connected=s.ingest.connected, **info)`, `features.pairing` | `transports` replaces `bridge` |
| `PUT /devices/{device_id}/name` (`rename_device`) | `in_catalog` else 409; `clean_name` (422); `name_taken` (409); `bridge_request("device/rename", {"from": ieee_of, "to"})`; audits `device.rename`; 503 / 504 / 409 | Core route → owning transport `rename`; 409 without the flag |
| `GET /devices/{device_id}/messages` (`messages`) | Admin; `storage.list_messages` | Core route; 409 without `raw_messages` |
| `POST /devices/{device_id}/commands` (`command`) | `remote.is_setting` (422), `_validate_command`, builds `topic = f"{s.ingest.base}/{name}/set"`, audits `device.command`, `ingest.publish_set`, `commands.record`; `CommandOut` carries **`topic`** | Core → owning transport `write`; `topic` is Zigbee2MQTT-shaped (section 5) |
| `PUT /devices/{device_id}/remote-settings/{key}` | `remote.request` | Core; 409s replace the 404 |
| `PUT /devices/{device_id}/automation/{prop}` (`put_automation`) | Stores `r.model_dump()` | #208 |
| `POST /bridge/permit-join`, `DELETE /bridge/permit-join` | `require_pairing`, router check `d.info.type != "Router"`, `bridge_call(... "bridge.permit_join" ...)` | Move to `/api/v1/transports/zigbee2mqtt/permit-join` |
| `DELETE /devices/{device_id}` (`remove_device`) | Admin; `require_pairing` (403); `get_device`; **404** when not `in_catalog`; `bridge_call("device/remove", {"id": ieee_of, "force"})`, audits `device.remove` | Core route → owning transport `remove` |
| `POST /devices/{device_id}/interview`, `POST /devices/{device_id}/configure` (`maintain`, `interview_device`, `configure_device`) | 409 when not `in_catalog`, `tracker.reserve`, audits `device.<what>`, `bridge_send`, `tracker.record` | Move under `/api/v1/transports/zigbee2mqtt/` |
| `GET /maintenance` (`list_maintenance`) | Admin | Moves |
| `GET /events` (`events`) | Description lists `catalog`, `bridge`, `pairing`, `maintenance` | Update |

* Helpers that move: `require_pairing` is shared by permit-join and remove, so it stays core for remove; `bridge_call` and `maintain` move.
* Schemas in `api/schemas.py` that move or go: `BridgeOut`, `PermitJoinIn`, `PermitJoinOut`, `MaintenanceRequestOut`.
* Schemas that stay: `RenameIn`, `RenameOut`, `MessageOut`, `CommandOut`.
* Descriptions naming Zigbee2MQTT or "exposes" in `DeviceOut.id`, `DeviceOut.state`, `RenameIn`, `CommandIn.property` and the module docstring need neutral wording.

### `app/src/sensable/api/app.py` `build_services`

* It builds `Ingest`, `RemoteSettings(... [Zigbee2MQTT(ingest.publish_set)] ...)`, sets `remote.enabled`, `remote.start`, `ingest.remote`, `features.listeners` (`remote.on_features`, `PairingCloser(...).on_features`), `Automations(..., ingest)`, `ingest.automations` and `MaintenanceTracker(bus)`.
* The `Services` dataclass has the fields `ingest`, `commands` and `maintenance`.
* `create_app` takes `kinds` and `types` (discovery when None). It has no `transports` parameter yet; the pattern to copy is `panels/kind.py` `installed()` → `discover("sensable.panels.kinds", "KIND")`.
* The app description says "Zigbee2MQTT monitoring API".

### Other core modules

* **`features.py`:** the `pairing` key stays core (`KEYS = ("control", "pairing", "metrics")`, `Features.pairing`). Only its effects move.
* **`pomerium.py` `config_text`:** `base["z2m_route"]` adds a route from `https://{base['z2m_domain']}` to `http://zigbee2mqtt:8080`, `allow_websockets`, admins only. The base keys `z2m_route` and `z2m_domain` come from `setup.pomerium_base`.

### `app/src/sensable/setup.py`

* **Constants:** `ADAPTERS`; `MQTT_USERS = ("zigbee2mqtt", "sensable", "healthcheck")`, plus `simulator` with the `dev` profile.
* **Plan fields:** `adapter`, `serial_port`, `baudrate`, `rtscts`, `channel`, `base_topic`, `z2m_route`, `z2m_domain`.
* **`build_plan`:** always validates `SENSABLE_ZIGBEE_ADAPTER`, `SENSABLE_ZIGBEE_CHANNEL` (11 to 26) and `SENSABLE_ZIGBEE_BAUDRATE`, and reads `SENSABLE_ZIGBEE_SERIAL_PORT`, `SENSABLE_ZIGBEE_RTSCTS`, `SENSABLE_MQTT_BASE_TOPIC`, `SENSABLE_Z2M_PROXY_ROUTE` and `SENSABLE_Z2M_DOMAIN`.
* **`render_mosquitto`:**
  * passwd is built from `secrets/mqtt_<user>.txt`.
  * ACL: user `zigbee2mqtt` gets readwrite on `{b}/#`; user `sensable` gets read `{b}/#`, write `{b}/+/set` through `{b}/+/+/+/set`, and write on five `bridge/request/*` topics (permit_join, device/remove, device/rename, device/interview, device/configure); `healthcheck`; `simulator`.
* **`render_z2m`:** writes `data/z2m/secret.yaml` (from `mqtt_zigbee2mqtt.txt`) and `data/z2m/configuration.yaml`, and refuses a channel change.
* **`pomerium_base`:** passes `z2m_route` and `z2m_domain`.
* **`render_local_ca`:** always includes `p.z2m_domain` in the certificate names, even with the route off.
* **`render_app`:** writes `SENSABLE_MQTT_BASE_TOPIC` into `data/app.env`, and creates an empty `mqtt_simulator.txt` and `postgres_password.txt`.
* **`run`:** always calls `render_z2m`.
* **There is no "check" in setup.py** (section 5).

### `sensable` (CLI script)

* `cmd_pair` reads `secrets/mqtt_zigbee2mqtt.txt` and runs `mosquitto_pub -u zigbee2mqtt` on `${SENSABLE_MQTT_BASE_TOPIC:-zigbee2mqtt}/bridge/request/permit_join` (#150).
* `cmd_setup` and `cmd_check` use `${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}` from the shell (#150).
* `cmd_check` runs `dc config --quiet` and then `sensable check-config`. Only `config/sensable.yaml` is mounted; the app's `check-config` (`__main__.py`) loads only the site config.
* `cmd_backup` stops and starts `zigbee2mqtt`. The usage text says "pair [seconds] open Zigbee permit-join".

### `compose.yaml`

* **`zigbee2mqtt` service:** profile `zigbee`; `group_add: ${SENSABLE_SERIAL_GID:-20}`; `devices: ${SENSABLE_ZIGBEE_SERIAL_PORT}`; port `${SENSABLE_Z2M_FRONTEND_BIND:-127.0.0.1}:${SENSABLE_Z2M_FRONTEND_PORT:-8080}:8080`.
* **`app` service:** `SENSABLE_MQTT_PASSWORD_FILE: /run/secrets/mqtt_sensable`; `secrets: [mqtt_sensable, vapid_private]`.
* **`simulator` service:** `MQTT_BASE_TOPIC: ${SENSABLE_MQTT_BASE_TOPIC:-zigbee2mqtt}`, `SENSABLE_SIM_CHANNEL: ${SENSABLE_ZIGBEE_CHANNEL:-25}`, `MQTT_USERNAME: simulator`, `MQTT_PASSWORD_FILE: /run/secrets/mqtt_simulator`.
* **`mosquitto` service:** mounts `./secrets/mqtt_healthcheck.txt`.
* **Top-level `secrets:`** `mqtt_sensable`, `mqtt_simulator`, `vapid_private`, `postgres_password`.
* **Profile comments** name `zigbee` and `dev`.

### `app/src/sensable/config.py` `Settings`

Env prefix `SENSABLE_`. These are its MQTT/Zigbee fields:

| Field | Env name | Default |
|---|---|---|
| `mqtt_host` | `SENSABLE_MQTT_HOST` | `mosquitto` |
| `mqtt_port` | `SENSABLE_MQTT_PORT` | `1883` |
| `mqtt_username` | `SENSABLE_MQTT_USERNAME` | `sensable` |
| `mqtt_password_file` | `SENSABLE_MQTT_PASSWORD_FILE` | `None` (Compose sets `/run/secrets/mqtt_sensable`) |
| `mqtt_base_topic` | `SENSABLE_MQTT_BASE_TOPIC` | `zigbee2mqtt` |

* The command and remote fields (`command_resend_after`, `command_max_sends`, `remote_resend_after`, `remote_max_sends`, `remote_limit`) stay core.
* There is no `transports` field yet.
* The app reads no `ZIGBEE_*` or `Z2M_*` keys; only setup and Compose do.

### `simulator/`

* It reads unprefixed `MQTT_HOST`, `MQTT_PORT`, `MQTT_USERNAME`, `MQTT_PASSWORD_FILE` / `MQTT_PASSWORD`, `MQTT_BASE_TOPIC` (default `zigbee2mqtt`) and `LOG_LEVEL`, plus `SENSABLE_SIM_DEVICES`, `SENSABLE_SIM_SPEED`, `SENSABLE_SIM_TICK` and `SENSABLE_SIM_CHANNEL`.
* It needs no code change; only Compose's mapping of `SENSABLE_MQTT_BASE_TOPIC` and `SENSABLE_ZIGBEE_CHANNEL` does.

## 2. Web

Files outside tests that name the bridge, Zigbee2MQTT, pairing, maintenance or raw messages:

| File | What it reads or does | Phase 2 |
|---|---|---|
| `web/src/App.svelte` | Banners: `!app.site.bridge.mqtt_connected` → "Not connected to the MQTT broker."; `bridge.state === 'offline'` → **"Zigbee2MQTT is offline."** | One banner per transport, "<title> is offline", plus disconnected |
| `web/src/lib/types.ts` | `Site.bridge {state, version, coordinator, channel, permit_join, permit_join_end, mqtt_connected}`; `Site.features.pairing`; `Device.in_catalog`, `Device.type` | `transports` |
| `web/src/lib/state.svelte.ts` | `maintenance` store; `loadMaintenance` → `GET /maintenance`; SSE `maintenance`, `catalog` (reloads devices and panels), `bridge` (`Object.assign(site.bridge, m)`), `pairing` (`applyPairingEvent`); `loadSite` comment about bridge changes (#168) | `transport` event; maintenance moves |
| `web/src/components/Pairing.svelte` | `site.bridge.permit_join` / `permit_join_end`; `POST` / `DELETE /bridge/permit-join`; router list `d.type === 'Router' && d.in_catalog`; "not supported by Zigbee2MQTT" | Move to the transport folder |
| `web/src/lib/pairing.ts` | `PairingEvent`, `applyPairingEvent`, `countdown`, `secondsLeft`, `JoinEntry` | Move |
| `web/src/components/DeviceMaintenance.svelte` | `POST /devices/{id}/{interview\|configure}` | Move; new paths |
| `web/src/lib/maintenance.ts` | `MaintenanceRequest`, `mergeRequest(s)`, `latestRequest`, `outcomeLine`, `rowLine`, `GRACE_MS`; text "Zigbee2MQTT: …" | Move |
| `web/src/components/SetupDevices.svelte` | `RenameDevice` and `DeviceMaintenance` in the set-up panel; `app.maintenance` | Becomes a slot |
| `web/src/components/RenameDevice.svelte` | Heading "Rename in Zigbee2MQTT" (calls core `PUT /devices/{id}/name`) | Stays core; shown with the `rename` flag; `<title>` in the text |
| `web/src/routes/Device.svelte` | `canRemove = features.pairing && admin && in_catalog`; `loadRaw` → `GET /devices/{id}/messages`; Remove / Force remove texts naming Zigbee2MQTT; RenameDevice and DeviceMaintenance when admin && `in_catalog`; "not in Zigbee2MQTT's device list" | Capability-gated |
| `web/src/routes/Devices.svelte` | `{#if app.site?.features.pairing}<Pairing/>` | Becomes a slot |
| `web/src/routes/Settings.svelte` | About section: Zigbee2MQTT version/state, Coordinator, Channel from `site.bridge` | Transports list from `health()` |
| `web/src/components/Features.svelte` | The pairing toggle text ("join the Zigbee network") | Spec is silent on hiding it |
| `web/src/routes/Dashboard.svelte` | Empty state "once Zigbee2MQTT reports them" | Wording |
| `web/src/components/DeviceSettings.svelte` | "Blank shows its Zigbee2MQTT name" | Wording |

Web tests that pin this:

* `lib/state.test.ts` (30 tests; the `bridge and pairing events` describe, `/maintenance` response)
* `lib/pairing.test.ts` (7)
* `lib/maintenance.test.ts` (7)
* `components/DeviceMaintenance.test.ts` (7)
* `components/SetupDevices.test.ts` (21; `/maintenance` reads, "closes when Zigbee2MQTT stops listing")
* `routes/Device.test.ts` (21; maintenance controls versus `features.pairing`, "a device Zigbee2MQTT no longer lists")
* `routes/Devices.test.ts` (7; "Pair devices while pairing is on", `bridge` fixture)
* `routes/Admin.test.ts` (4; `bridge` fixture)
* `routes/Settings.test.ts` (13; `bridge` fixture)
* `App.test.ts` (6; `bridge` fixture)
* `components/Features.test.ts` (8; the pairing key)
* `components/DeviceSettings.test.ts` (26; the "Zigbee2MQTT name" text)
* `components/DeviceAlerts.test.ts` and `lib/setup.test.ts` (wording)
* `routes/DeviceCommands.test.ts` (`features` fixture)

There is no web transport registry. The pattern to copy is `web/src/panels/registry.ts` (`import.meta.glob('./kinds/*/index.ts', { eager: true })` → `PANEL_KINDS`) and its `registry.test.ts`.

## 3. Tests that pin current behavior

Counts are `def test_` per file.

**Whole files that are Zigbee2MQTT-specific and move into `transports/zigbee2mqtt/tests/`:**

| File | Tests | What it covers |
|---|---|---|
| `test_pairing.py` | 23 | `FakeZ2M`, permit-join routes (`PERMIT`), remove, join events, `PairingCloser` |
| `test_maintenance.py` | 29 | `FakeMaintenanceZ2M`, interview/configure/`/maintenance`, bridge timeouts |
| `test_rename.py` | 21 | `FakeZ2M`, `clean_name`, `name_taken`, `name_refs` (the last stays core) |
| `test_catalog.py` | 2 | `parse_bridge_devices` |
| `test_device_ids.py` | 8 | Phase 1: zigbee IDs and placeholders (transport); reference resolution and shared names (core) |
| `test_ingest.py` | 22 | Republish, bridge noise, slash names, placeholder merge, derived values. Split: parse tests to the transport, derived/storage tests to core. On the TimescaleDB list |

**Core tests that drive the core through Zigbee2MQTT feeds** (`feed(..., "zigbee2mqtt/bridge/devices", bridge_devices())`, `zigbee2mqtt/<name>` state, or `svc.ingest.client = FakeClient`):

| File | Tests |
|---|---|
| `test_automations.py` | 74 |
| `test_remote_settings.py` | 42; constructs `Zigbee2MQTT(publish)`; pins 404 in `test_a_key_not_listed_is_404`, `test_an_unknown_or_hidden_device_is_404`, `test_a_device_that_left_the_list_is_404` |
| `test_device_settings.py` | 39 |
| `test_alert_settings.py` | 37 |
| `test_alert_device.py` | 34 |
| `test_panels.py` | 33 |
| `test_commands.py` | 30; `FakeClient`, `catalog()`, `CommandOut.topic` |
| `test_locations.py` | 27 |
| `test_users.py` | 23 |
| `test_units_retention.py` | 23 |
| `test_alert_ack.py` | 22 |
| `test_alerts.py` | 19 |
| `test_site_settings.py` | 17 |
| `test_features.py` | 16; `PERMIT = "/api/v1/bridge/permit-join"` |
| `test_prefs.py` | 14 |
| `test_migrations.py` | 14 |
| `test_api.py` | 14; `test_health` pins `checks == {"database": True, "mqtt": False}`; `test_roles_messages_and_control`; `test_openapi_in_sync` |
| `test_push.py` | 3 |
| `test_derived_backfill.py`, `test_storage_reset.py` (+ `storage_reset_sequence.py`) |: |

**Kind tests that feed Zigbee2MQTT:**

* `panels/kinds/chart/tests/test_chart.py` (65; imports `zigbee_id`, calls `ingest.handle` directly)
* `test_chart_kinds.py` (5)
* `designations/types/powered_appliance/tests/test_applies.py` (6) and `test_periods.py` (15; calls `ingest.handle` directly)

**Setup, CLI and config:**

* `test_setup.py` (33). It pins `SENSABLE_ZIGBEE_CHANNEL`, the z2m `configuration.yaml`, `test_app_acl_allows_only_commands_and_five_bridge_requests`, `test_simulator_acl_*`, `test_channel_change_after_network_formed_is_refused`, CA names including `z2m.<domain>`, and `SENSABLE_MQTT_PORT` as the "not setup's to check" variable.
* `test_cli.py` (3; Compose version only).
* `test_pomerium_render.py` (13; base dicts carry `z2m_route` / `z2m_domain`).
* `test_config.py` (11).

**CI and e2e:**

* `tests/ci/test_kind_removal.py` pins the four `kind_dirs` and the loop in `.github/kind-removal`.
* `tests/e2e/run.sh` and `tests/e2e/proxy.sh` write `.env` heredocs, with no `SENSABLE_TRANSPORTS`.
* `proxy.sh` appends `SENSABLE_Z2M_PROXY_ROUTE=true`.
* `tests/e2e/test_e2e.py` (24) has `test_reinterview_and_reconfigure` (fetches `/api/v1/devices/${id}/interview`, matches "Zigbee2MQTT: …" texts) and the "Pair devices" region tests.

**Simulator:** `simulator/tests/test_sim.py` (27) is unaffected.

The scale behind criterion 11 is about 29 files and about 780 tests that reach the core only through Zigbee2MQTT topics and its fixture.

## 4. Env and settings rename list

| Current | Read in | New name |
|---|---|---|
| `SENSABLE_MQTT_HOST` + `SENSABLE_MQTT_PORT` | `config.Settings.mqtt_host` / `mqtt_port` (app only); `test_setup.py` uses `MQTT_PORT` as an app-only example | `SENSABLE_ZIGBEE2MQTT_MQTT_URL` (default `mqtt://mosquitto:1883`), stated |
| `SENSABLE_MQTT_USERNAME` | `Settings.mqtt_username`; also forms the client ID `sensable-<user>` | `SENSABLE_ZIGBEE2MQTT_*`, exact suffix unstated (`_MQTT_USER` or `_USERNAME`); the client ID becomes `sensable-zigbee2mqtt` |
| `SENSABLE_MQTT_PASSWORD_FILE` | `Settings.mqtt_password_file`; `compose.yaml` app env `/run/secrets/mqtt_sensable` | Not named. The spec says the password moves to `secrets/transports/mosquitto.txt` (`/run/secrets/transports/mosquitto.txt`); whether a `_PASSWORD_FILE` field remains is unstated |
| `SENSABLE_MQTT_BASE_TOPIC` | `Settings.mqtt_base_topic`; `setup.build_plan` (ACL, z2m config); `render_app` (→ `data/app.env`); `compose.yaml` simulator `MQTT_BASE_TOPIC`; `sensable` `cmd_pair`; docs/plans/configurability.md | `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` |
| `SENSABLE_ZIGBEE_ADAPTER` | setup `build_plan`; `.env.example`; README; docs/hardware-day.md | `SENSABLE_ZIGBEE2MQTT_ADAPTER` |
| `SENSABLE_ZIGBEE_SERIAL_PORT` | setup; compose `devices:`; `.env.example`; README; hardware-day.md | `SENSABLE_ZIGBEE2MQTT_SERIAL_PORT` |
| `SENSABLE_ZIGBEE_BAUDRATE` | setup; `.env.example`; hardware-day.md | `SENSABLE_ZIGBEE2MQTT_BAUDRATE` |
| `SENSABLE_ZIGBEE_RTSCTS` | setup; `.env.example`; hardware-day.md; configurability.md | `SENSABLE_ZIGBEE2MQTT_RTSCTS` |
| `SENSABLE_ZIGBEE_CHANNEL` | setup; compose simulator `SENSABLE_SIM_CHANNEL`; `.env.example`; `test_setup.py`; hardware-day.md; configurability.md | `SENSABLE_ZIGBEE2MQTT_CHANNEL` (named) |
| `SENSABLE_SERIAL_GID` | compose `group_add`; `.env.example`; hardware-day.md | `SENSABLE_ZIGBEE2MQTT_SERIAL_GID` |
| `SENSABLE_Z2M_FRONTEND_BIND` / `_PORT` | compose ports; `.env.example`; hardware-day.md | `SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND` / `_PORT` |
| `SENSABLE_Z2M_PROXY_ROUTE` | setup → `pomerium_base` → `pomerium.config_text`; `.env.example`; docs/exposure.md; hardware-day.md; configurability.md; `tests/e2e/proxy.sh` | `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE` (named) |
| `SENSABLE_Z2M_DOMAIN` | setup (`z2m_domain`, CA names); `.env.example` (commented) | `SENSABLE_ZIGBEE2MQTT_DOMAIN` |
| (new) `SENSABLE_TRANSPORTS` | setup, CLI, app; e2e heredocs; `.env.example` |: |
| (new) `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES` | the transport's settings model | default 500 |

Secret files:

* `secrets/mqtt_sensable.txt` becomes `secrets/transports/mosquitto.txt`: the Compose `mqtt_sensable` secret goes, a bind mount of `./secrets/transports` replaces it, and `render_mosquitto` hashes the new file for user `sensable`.
* These stay outside `secrets/transports/`: `mqtt_zigbee2mqtt.txt` (the container, and `cmd_pair`), `mqtt_healthcheck.txt` and `mqtt_simulator.txt`.

The CHANGELOG cutover should say whether the owner moves the old file or lets setup generate a new one. Setup's `_stale` mtime check would rehash either way.

## 5. Spec claims that are wrong or stale, and silences

**Wrong or stale:**

1. **"`check` … fails naming it" (Connections; criterion 13).** `./sensable check` (`cmd_check`) runs `dc config --quiet` plus `sensable check-config` (`__main__.py`). That loads only `config/sensable.yaml` and never reads `.env`. Nothing called `check` exists in `setup.py`. Phase 2 must add `.env` validation to check, for example by running setup's `build_plan` with no rendering.
2. **`discover("sensable.transports", "transport")`.** The signature matches `discover(package, attr, models=())`. However, existing add-ons export upper-case `KIND` / `TYPE`, and the spec's lower-case `transport` export breaks that convention. Not wrong, but inconsistent.
3. **`devices.transport`.** `storage/tables.py` comments "The transport that first reported the device", and `Storage.upsert_device` / `record_state` set it only on insert. The spec says the device belongs to "the transport that last sent an event". Code and comment must change.
4. **"Remove keeps today's gates and their order … then the 409s".** Today, after `require_pairing`, a device not `in_catalog` answers **404**, not 409. The spec does not say whether a removed or unlisted device answers 404 or 409.
5. **"These 409s replace the 404 'device not found' that `RemoteSettings.request` answers".** Accurate (`RemoteError(404, "device not found")`). But `test_a_device_that_left_the_list_is_404` pins 404 for a device that left the list, while its transport stays enabled. The spec covers only "not enabled" and "lacks a flag".
6. **`_setting_type` in `app/src/sensable/remote/zigbee2mqtt.py`.** Correct. Note that `Zigbee2MQTT._value` (boolean→`value_on`/`off` for display) and the bool→`value_on`/`off` conversion in `Zigbee2MQTT.write` sit in the same file. Once settings move to the core, the core needs `_value`, while `write`'s conversion and `confirms` stay with the transport.
7. **Verified correct:** `render_app` writes `data/app.env`; `Ingest.run`, `Ingest._state` and `Ingest._availability` exist; the routes `/bridge/permit-join`, `/devices/{id}/interview`, `/devices/{id}/configure` and `/maintenance` exist; `bridge` in `GET /api/v1/site`; the "Zigbee2MQTT is offline" banner (`App.svelte`); `features.pairing`; `Registry.apply_catalog` and `Storage.sync_catalog` handle placeholders; the pairing event already carries `device` with the `zigbee:` prefix; Mosquitto is unprofiled.
8. **"Mosquitto users" are incomplete in the spec.** Setup has four users (`zigbee2mqtt`, `sensable`, `healthcheck`, `simulator`). The spec names only `sensable` (and `generic` in phase 3). It does not say that user `zigbee2mqtt` and its ACL (`readwrite {b}/#`) should be written only when the transport is enabled, nor how the five `bridge/request/*` write lines move into the transport's `setup` hook.

**Silences Phase 2 has to fill:**

1. **What the contract's `core` gives a transport.** `build(settings, core)` gets "a read-only device view". The Zigbee2MQTT transport also needs:
   * an MQTT publish for arbitrary topics (bridge requests), behind the core's `+` / `#` / empty-segment refusal;
   * bus publish for its own live events (`pairing`, `maintenance`);
   * audit writes (`bridge.permit_join`, `device.remove`, `device.rename`, `device.interview` / `configure`);
   * a `Features` listener (`PairingCloser`) and `features.pairing`;
   * a connected state (`publish_set` raises when `client is None`).
2. **Where `permit_join` / `permit_join_end` go.** Today they are in `BridgeOut` and the `bridge` event, and the Pairing card reads them. `health()` lists only version, coordinator and channel as facts.
3. **The shape of `transports` in `GET /site`.** Fields such as kind, title, experimental, capabilities, enabled, connected, upstream state and facts are unstated. The web needs capabilities to hide pairing, maintenance, raw messages, rename and remove.
4. **`DeviceOut` likely needs a `transport` field** (owning kind, and whether it is enabled) so the device page can gate on the owning transport's flags.
5. **The web contract.** There is no table like kind-add-ons' "Web panel kind". Unstated: slots (Devices-page section for the Pairing card, device-page admin section for maintenance, the set-up panel in `SetupDevices.svelte`), and discovery via `import.meta.glob('./transports/*/index.ts')`. Conflict 8 says "a slot the core renders", nothing more.
6. **The `bridge.mqtt_connected` banner ("Not connected to the MQTT broker") and `/readyz` `checks.mqtt`.** With N connections, or none when `SENSABLE_TRANSPORTS` is empty, the meaning is undefined. `test_health` pins `"mqtt": False`.
7. **`CommandOut.topic`** returns a Zigbee2MQTT topic string from a core route.
8. **Prometheus.** Does `sensable_mqtt_messages_total` gain a `transport` label? Its existing `kind` values (`catalog`, `republished`) are Zigbee2MQTT concepts. `test_ingest.py` reads the metric with `{"kind": kind}`. The refusals of criterion 17 (namespace, id_pattern, replacement, cap, size) need labels.
9. **The `catalog` live event.** The web reloads devices and panels on it. The spec does not say it is kept, nor whether it fires once per message or per `DeviceSeen`.
10. **What `in_catalog` / `removed` mean once neutral.** `Device.removed` uses `is_placeholder`, and `in_catalog` is read across the core (`alerts.py`, `layout.py`, `device_settings.py`, `alert_config.py`, `panels/kind.py`, `panels/kinds/chart/settings.py`, `naming.py`, `routes.list_hidden_devices`, web `Device.svelte`, `Pairing.svelte`, `setup.ts`).
    * A device created from a bare `Report` is not `in_catalog`, so it reads as `removed` and is hidden from `visible()`.
    * Harmless for Zigbee2MQTT, but phase 3 generic devices would vanish.
    * Recommendation: decide now that "listed" is set by `DeviceSeen` and cleared only by `DeviceList`, and that a device known only from a report is shown.
11. **"Provisional" IDs.** How does the core know an ID is provisional (`unknown-<hash>`), both for `removed` and for the replace rule? Options are an `id_pattern` sub-pattern, a contract member `provisional(id)`, or a stored flag. `Storage.sync_catalog`'s merge (moves `messages`, `readings`, `alert_events`; drops `readings_hourly` and `alert_state`) must become generic.
12. **Discovery and enabling of transports.**
    * Following kinds: add `create_app(..., transports=None)` (discovery's `installed()` when None) and a `Settings.transports` field.
    * `SENSABLE_TRANSPORTS` as `list[str]` in pydantic-settings is parsed as JSON. A plain `zigbee2mqtt` in `data/app.env` fails, so setup must write it as a JSON array (add it to `LIST_SETTINGS`) or the field must be a string with a validator.
    * Tests pass the probe transport explicitly, and discovery never finds `app/tests/transports/`. The spec does not say how a test enables it (for example `Settings(transports=["probe"])` plus `create_app(transports=[PROBE])`).
13. **Which `SENSABLE_ZIGBEE2MQTT_*` keys belong in `settings_model`.** "Its fields are the `.env` keys setup passes to the app", but adapter, serial port, baud rate, rtscts, channel, GID, frontend bind/port, proxy route and domain are setup- or Compose-only. Two plausible splits: the app model holds URL, user, base topic, max devices and password file, and setup keeps its own list; or everything is in one model and passed through.
14. **Pomerium route and CA name in the contract.** The transport `setup` hook "writes its files and names Mosquitto users and ACL lines". Yet the Pomerium route (`pomerium.config_text`, core) and the CA name (`render_local_ca`) are listed as Zigbee2MQTT-only. The hook must also contribute an admin-only Pomerium route and extra certificate names, or the core keeps a named exception.
15. **Pairing toggle and feature with zigbee2mqtt off.** Does Admin > Features still offer "pairing"? (`Features.svelte`, `KEYS`)
16. **Property overrides.**
    * Needs migration `0019` (head is `0018_namespaced_device_ids.py`, revision `"0018"`): table `property_overrides` (`device_id`, `property`, `fields` JSON, likely primary key `(device_id, property)`).
    * It needs adding to `storage_reset` and to the TimescaleDB test list if new storage tests appear.
    * Unstated:
      * the `PropertyOut` shape for "which layer each field came from";
      * the audit action names;
      * what an override of `type` does to `to_value` for stored state;
      * how `settable` maps to the `SETTABLE` bit;
      * whether overrides apply to derived properties.
17. **`WriteFailed` in phase 2.** Criterion 11 drives `WriteFailed` through the core. In phase 2 only remote-settings requests have IDs. The `remote_settings.kind` column and delayed-write commands are not in the phase 2 bullets; they arrive with phase 3 (generic `delayed_writes`). Say so, or bring the migration forward.
18. **Locking.** `parse` "performs no I/O" but `is_republish` needs `dev.state`. Today it is computed under `registry.lock` together with the merge. The transport reads state through the device view without the lock, which is safe only while each connection applies messages sequentially; state that.
19. **The `transport` live event's payload, and whether `pairing` and `maintenance` keep their event names.** Probably yes.
20. **Audit action names** `bridge.permit_join` and `device.remove` / `rename` / `interview` / `configure`: kept, presumably, since history and phase 1's migration key on them.

**Conflict to raise: criterion 10 against criterion 11** (section 3's numbers). Options:

* **(a)** Rewrite the roughly 25 core test files onto a probe transport with neutral helpers (`seen(c, id, name, specs)`, `report(c, id, values)`, `available(c, id, state)`) and a neutral fixture converted once from `bridge_devices.json`. Largest diff; satisfies 11; breaks 10's "changed only for…" wording.
* **(b)** Move the Zigbee2MQTT-fed core tests into `transports/zigbee2mqtt/tests/`. That satisfies 10's wording, but the core would barely be tested without the transport, which defeats the point of 11.
* **(c)** Keep the Zigbee2MQTT-fed tests where they are for criterion 10, and add a smaller probe-driven core suite for criterion 11, skipping or deselecting the Zigbee2MQTT-fed core tests in `kind-removal`. A deselect list is fragile.

(a) is the honest reading of 11. It needs criterion 10 reworded to "changed for the moved imports, IDs, routes, `transports`, and the throwaway transport in place of Zigbee2MQTT feeds".

## 6. The four bundled issues

**#208: an automation rule's sensor is stored by friendly name.**

* **Location:** `api/routes.py` `put_automation` builds `rules = [r.model_dump() for r in body.rules]` after checking `sensor = s.registry.get(r.sensor)`. `automations.py` `Automations.save` writes `r["sensor"]` into `automation_rules.sensor_id`. The re-evaluation in `Automations` compares `rule.sensor == dev.id`.
* **Minimal fix:** collect the resolved sensors in the validation loop and store `{**r.model_dump(), "sensor": sensor.id}`. Test: a PUT with a friendly name stores and returns the ID, and the rule re-evaluates on that sensor's report. Rows already stored with a name are left as they are (migration 0018 kept names).
* **Where it lands:** independent of the restructure; first commit, short path.

**#209: `ieee_address` and `friendly_name` from `bridge/devices` are trusted.**

* **Location:** `catalog.py` `parse_bridge_devices` checks only `if not ieee or not name: continue`. A non-string or oversized address breaks `zigbee_id` / `apply_catalog`, overflows `devices.id` `String(64)` on PostgreSQL, or a `|` breaks the `alert_state.key` split.
* **Minimal fix:** require `isinstance(ieee, str)` matching `^0x[0-9a-f]{16}$`, and `name` a non-empty string of at most 255 characters (`devices.friendly_name String(255)`). Refuse and log the entry naming it.
* **Where it lands:** naturally in the Zigbee2MQTT parser; the core's `id_pattern` refusal (criterion 17) then backs it up for every event. It can land first in `catalog.py` and move with the parser.

**#210: after a restart, topic messages for a reused name can reach the removed device.**

* **Location:** `registry.py` `Registry.load_rows` indexes in `Storage.list_devices` row order (`select(devices)`, unordered), and `_index` overwrites `by_name`. `resolve_topic_name` then returns whichever row came last.
* **Minimal fix:** index listed devices last, for example iterate `sorted(rows, key=lambda r: bool(r.get("in_catalog")))`.
* **Where it lands:** in phase 2, name-to-ID resolution for topics belongs in the Zigbee2MQTT transport's own name index, seeded from the core's device view at `build` and rebuilt on each `bridge/devices`. Seed it preferring listed devices. Fixing it first in `load_rows` (test-first) keeps the behavior through the move.

**#150: the `./sensable` CLI reads `SENSABLE_IMAGE`, `SENSABLE_VERSION` and the base topic from the shell, not `.env`.**

* **Location:** the `sensable` script. `cmd_setup` and `cmd_check` use `"${SENSABLE_IMAGE:-sensable}:${SENSABLE_VERSION:-local}"`, while `dc build app` tags the image from `.env`. `cmd_pair` uses `${SENSABLE_MQTT_BASE_TOPIC:-zigbee2mqtt}`.
* **Minimal fix:**
  * Take the image from Compose, which already reads `.env`, for example `docker compose config --images` filtered to the app service.
  * In `cmd_pair`, read `data/app.env` (rendered and validated by setup) for `SENSABLE_TRANSPORTS` (refuse unless it contains `zigbee2mqtt`, per the spec) and for `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC`.
  * Then document `SENSABLE_IMAGE`, `SENSABLE_VERSION` and the base topic in `.env.example`; env-passthrough.md left them out because of this bug.
* **Where it lands:** the CLI commit of phase 2, together with the `pair` refusal and the key rename.

## 7. Proposed module layout and work order

**Core** (`app/src/sensable/`):

* `properties.py`: renamed from `catalog.py`. Holds `PropertySpec`, `DeviceInfo(id)`, `infer_spec`, `DIAGNOSTIC`, `REPORTED`, `SETTABLE`, `GETTABLE`, plus the layer resolution (override → self-description → inference) and the `setting_type` / `TYPES` / `setting_value` moved from `remote/zigbee2mqtt.py`.
* `transports/__init__.py`: the contract.
  * `Capability` flags and a `TransportPlugin` / `RunningTransport` Protocol.
  * Event dataclasses `DeviceSeen`, `DeviceList`, `Report`, `Availability`, `Health`, `WriteFailed`.
  * `installed()` → `discover("sensable.transports", "transport")`.
  * A `Core` facade handed to `build`: device view, `publish(topic, payload, qos)` with the topic refusal, `bus_publish`, `audit`, `features`, `connected`.
  * Only subpackages are discovered, so `__init__.py` may hold code.
* `connections.py`: one MQTT client per enabled transport (`Ingest.run`'s loop, `mqtt://` / `mqtts://` with a default SSL context, client ID `sensable-<kind>`, the 64 KiB drop, logs that carry no secrets). Publishes the `transport` live event on connect and disconnect.
* `ingest.py`, rewritten as the core applier. Applies events from a transport in order: refusals (namespace, `id_pattern`, foreign replacement, device cap) with counting and logging; device creation on an unknown ID; the current `_state` / `_availability` bodies; `DeviceSeen` / `DeviceList` with the generic provisional merge (from `Storage.sync_catalog`); `devices.transport` updated on each event; `WriteFailed` → `RemoteSettings`.
* `registry.py`:
  * `apply_seen` and `apply_list` replace `apply_catalog`.
  * `resolve_topic_name` leaves for the transport.
  * `bridge` goes.
  * `Device` gains `transport`.
* `remote/__init__.py`: no `Transport` protocol. `RemoteSettings` takes a lookup from a device's owning transport; `settings()` is computed in the core; 409 "<title> is not enabled" / "<title> does not support <action>".
* `commands.py`: `CommandTracker.send` becomes `(device, prop, value)` via the owning transport.
* `automations.py`: uses the owning transport's connected state and write instead of `ingest`.
* `naming.py`: keeps only `name_refs`.
* `storage/migrations/versions/0019_property_overrides.py`: the `property_overrides` table. `remote_settings.kind` is deferred to phase 3 unless the owner says otherwise.

**Zigbee2MQTT package** (`app/src/sensable/transports/zigbee2mqtt/`):

* `__init__.py`: exports `transport`; `kind="zigbee2mqtt"`, `title="Zigbee2MQTT"`, namespaces `("zigbee",)`, `id_pattern` `0x[0-9a-f]{16}|unknown-[0-9a-f]{16}`, all flags.
* `settings.py`: `SENSABLE_ZIGBEE2MQTT_` model.
* `parser.py`: `flatten_exposes`, `parse_bridge_devices` (+#209), `is_republish`, topic routing, `placeholder_id`, `zigbee_id`, `ieee_of`, and the name index (+#210).
* `bridge.py`: `bridge_send`, `bridge_request`, `_response`, `_epoch_ms`.
* `write.py`: `write` and `confirms` from `remote/zigbee2mqtt.py`.
* `naming.py`: `clean_name`, `name_taken`.
* `maintenance.py`: the tracker, moved.
* `pairing.py`: `PairingCloser`, the `pairing` event.
* `router.py`: `permit-join`, `devices/{id}/interview`, `devices/{id}/configure`, `maintenance`, plus the `PermitJoin*` and `MaintenanceRequestOut` schemas.
* `setup.py`: `render_z2m`, plan validation (adapter, channel, baud rate), ACL lines and the `zigbee2mqtt` user, Pomerium route and CA name.
* `tests/`: the moved files from section 3, `conftest.py` importing `tests.conftest`, and the `bridge_devices.json` fixture.

**Web** (`web/src/transports/zigbee2mqtt/`): `index.ts` (slots), `Pairing.svelte`, `pairing.ts`, `DeviceMaintenance.svelte`, `maintenance.ts`, and their tests. On the core side, `web/src/transports/registry.ts` (+ test) is the glob registry.

**Throwaway transports** (`app/tests/transports/`):

* `probe/` (all flags, namespace `probe`).
* `probe_other/` (no optional flags, so the 409s can be tested; a second namespace, so foreign-replacement refusals can be tested).
* Topics such as `probe/<id>/seen|state|availability|failed` and `probe/list`, with JSON payloads mapping one-to-one onto events.
* An `__init__.py` exporting them like `app/tests/kinds/__init__.py`.
* Conftest gains `create_app(..., transports=[PROBE, PROBE_OTHER])`, `Settings(transports=[...])` and the neutral feed helpers.

**Commit order** (each keeps the suite runnable where possible):

1. Spec fill-ins: the decisions from section 5's silences and the criterion 10/11 rewording, recorded under Assumptions.
2. #208, #210, #209 at their current locations, each test-first (short path).
3. `catalog.py` → `properties.py` and the access-bit renames. Imports only; the suite stays green.
4. The contract module plus the probe transports, with unit tests for events and refusals (criteria 11, 17) and a core applier running beside the old `Ingest`.
5. `connections.py` with tests for disconnected state, failed connection, secret-free logs and TLS verification (criteria 16, 18).
6. The `zigbee2mqtt` package built on the contract (parser, bridge, write, maintenance, pairing, router, settings), tested with the moved Zigbee2MQTT tests. The old code still runs.
7. Switch the wiring in one commit:
   * `build_services` / `create_app(transports=…)`;
   * `RemoteSettings` / `CommandTracker` / `Automations` go through the owning transport;
   * the core routes call transports with 409s; the moved routes;
   * `SiteOut.transports` replaces `BridgeOut`, `DeviceOut.transport`;
   * `/readyz`;
   * delete `ingest`'s Zigbee2MQTT code, `remote/zigbee2mqtt.py`, `pairing.py`, `maintenance.py` and the Zigbee2MQTT code in `naming.py` / `storage/repo.py`;
   * `make openapi`.

   Keep conftest `feed` working by routing Zigbee2MQTT topics through the enabled `zigbee2mqtt` transport's `parse` and the core applier, so most tests change only in imports, IDs and routes. This is criterion 10.
8. Convert the core tests from Zigbee2MQTT feeds to the probe helpers (criterion 11).
   * Add `app/src/sensable/transports` and `web/src/transports` to `.github/kind-removal` and `tests/ci/test_kind_removal.py`.
   * Add `src/sensable/transports` to `app/pyproject.toml` `testpaths` and to the storage list in `.github/local-suite` and AGENTS.md.
9. Property overrides: migration 0019, storage, layer resolution, `PUT` / `DELETE /devices/{id}/properties/{property}/override`, audit, layer-annotated `PropertyOut` (criteria 14, 15).
10. Setup, Compose and CLI:
    * `SENSABLE_TRANSPORTS` (as a JSON-array pass-through) and per-transport `settings_model` pass-through;
    * `secrets/transports/mosquitto.txt` and the Compose mount; transport setup hooks for Mosquitto users and ACL;
    * Zigbee2MQTT config, Pomerium route and CA name only when enabled; the `zigbee` profile mismatch refusal;
    * `.env` validation in `check`; the env renames across compose, `.env.example`, README and docs;
    * `cmd_pair` refusal + #150; e2e heredocs `SENSABLE_TRANSPORTS=zigbee2mqtt` and `proxy.sh`'s `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE` (criteria 12, 13).
11. Web:
    * the transport registry and slots, per-transport banners and the Settings list;
    * move Pairing and maintenance; gate the device page on capabilities;
    * the override edit form;
    * update the vitest fixtures (`bridge` → `transports`) and the e2e reinterview path.
12. Docs and CHANGELOG cutover (add `SENSABLE_TRANSPORTS`, rename keys, move the MQTT secret, `./sensable setup`); amend env-passthrough.md, AGENTS.md's layout and storage list, ADR cross-references, and the spec `Status:` line.

**Do first:** settle the criterion 10/11 conflict (option (a) plus the rewording) and the `core` facade contents (silence 1). Every later commit depends on those two answers.
