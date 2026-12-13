# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **License notices ship with the app.** The image carries `LICENSE` and `NOTICE` in
  `/usr/share/doc/sensable/`, and the app serves the licenses of the packages its web app bundles
  at `/third-party-licenses.md` and `/third-party-licenses-sw.md` (the service worker), written
  by each build. `NOTICE` now carries the MIT license of zigbee-herdsman-converters, from which
  the simulator's device definitions and some test fixtures derive.
- **A demo with no sign-in provider** ([spec](docs/specs/lan-only-stack.md)). README's "Try it
  first" block runs the simulator demo on this machine's loopback address under lan-only, so a
  fresh clone reaches a working dashboard without an OAuth app or a real domain.
- **The web UI reloads itself after a deploy.** When a new app image installs its service worker
  and takes control, a tab left open across the deploy reloads once on its own and picks up the new
  version, so no manual refresh is needed. A first visit does not reload.
- **Version stamp in the UI.** The lower-right corner shows the running build's reference, which
  `./sensable` computes with `git describe --tags --always --dirty`: the version tag on a tagged
  release, the short commit hash when there is no tag, and the tag-with-commit-count form in
  between. Small grey text, selectable so it can be copied for a bug report; the image build stamps
  it into the web bundle.
- **Blue/green app upgrades** ([spec](docs/specs/blue-green-standup.md),
  [ADR-0032](docs/adr/0032-blue-green-app-behind-a-controlled-ingress.md)). Deploy a new app image
  beside the running one and switch between them, rolling back by cutting over to the old color:
  `./sensable standup` brings the idle color up parked, `cutover` stands the old container down,
  promotes the new one (running any expand-contract migration) and moves traffic through a
  controlled nginx ingress, and `retire` removes the old one. The authenticated session (held by
  Pomerium) is untouched; a brief read and write pause covers the switch, and exactly one container
  writes the database and broker at every instant. `./sensable status` shows each color's role and
  the ingress upstream.
- **Firmware updates** ([spec](docs/specs/firmware-updates.md),
  [ADR-0031](docs/adr/0031-firmware-updates-as-a-transport-capability.md)). A device's page shows
  its firmware: the version installed, the one available, release notes and progress while it
  updates, and a pill ("Update available", "Updating 37%") on the page and the device's card;
  on the page, the pill is a link to the Firmware section.
  With **Firmware updates** on under **Admin → Features** (`features.firmware`, off by default),
  an admin checks for an update and installs one, which Zigbee2MQTT finds in its own index;
  Sensable never sends a firmware file or address. A **Firmware update available** alert, off by
  default, notifies once per update with no reminders. The `sensable` MQTT user may now write
  `bridge/request/device/ota_update/check` and `bridge/request/device/ota_update/update`; after
  upgrading, run `./sensable build` then `./sensable up` so Mosquitto reads the new ACL. The
  simulator's plug has an update waiting.
- **Property overrides** ([spec](docs/specs/transports.md), phase 2b). A device's page lists each
  property's label, type, unit, range or values, whether it is settable, and which layer its
  spec comes from. An admin overrides any of those fields per device and property under
  **Properties**, and clears the override there; later reports are read with it, and stored
  readings are not rewritten; a `unit` override relabels and converts nothing. A derived
  property, and a device its transport no longer lists, cannot be overridden. A property an
  override makes settable is still written only with device control on and by an operator.
  On and off values are entered with a type (text, number or true/false), and enum values as a
  list of entries typed text or number, so a value such as `"1"` or one holding a comma is kept
  as typed, and clearing **Override** on a field the override names shows the value it would
  otherwise inherit. `PUT` and `DELETE` on `/api/v1/devices/{id}/properties/{property}/override`
  are audited and publish the `catalog` event, and each property in the API has `source`,
  `override` and `below`.
- **Rules on controls** ([spec](docs/specs/automations.md),
  [ADR-0027](docs/adr/0027-rules-act-while-true-with-a-winner-a-fallback-and-a-pause.md)). Under
  **Automation rules** on a plug's page, an admin sets rules that switch it from sensor readings
  ("On when Thermometer Lower below 55 °F"), which value wins when rules disagree, and a fallback
  for when a sensor goes quiet. Switching the plug by hand pauses its rules for an hour by default;
  **Resume**, or a command from the app, ends the pause. Rules act only while device control is on.
  A `TOGGLE` command for a property that has rules is refused.
- **Automation rules on a location's page** ([spec](docs/specs/automations-by-location.md)). A
  location's page lists the rules acting on the devices placed there, each with its status and a
  link to the device's page, where they are edited.
- **A Devices page** ([spec](docs/specs/devices-page.md)). **Devices** in the navigation lists
  every device as a card that opens its page, for everyone.
- **Change settings on devices** ([spec](docs/specs/remote-settings.md),
  [ADR-0026](docs/adr/0026-remote-settings-behind-a-transport-interface.md)). With device
  control on, an operator changes a device's settings (a Zigbee device's `config` values, such as
  temperature units or calibration) under **Settings on the device** on its page. A change is
  kept until a report from the device carries it, sent again when the device next reports, and
  shown as not confirmed after a day, across restarts. It goes through a transport interface,
  so another radio such as LoRa can be added. `ZBUI_REMOTE_RESEND_AFTER`,
  `ZBUI_REMOTE_MAX_SENDS` and `ZBUI_REMOTE_LIMIT` change the three numbers. The commands route
  no longer writes a property that is a setting.
- **A 6-hour time range** for charts and panels, beside 24 hours, 7 days, 30 days and a year
  ([spec](docs/specs/user-prefs.md), rule 6). The range buttons now read 6 h, 24 h, 7 d, 30 d and
  1 y so all five fit on one line on a phone; screen readers still hear each in full.
- **Name the app** ([spec](docs/specs/app-name.md)). `app_name` in `config/zbui.yaml` replaces
  "zbui" wherever the UI names the software. It is stored at start, with an audit row, whenever it
  changes; removing it keeps the last name set. API refusals no longer name the software.
- **Set the temperature unit and how long data is kept in zbui**
  ([spec](docs/specs/units-retention.md)). Under **Admin → Site**, an admin moves the site's
  temperature unit and the retention of raw messages and readings from `config/zbui.yaml` into
  zbui with a one-way switch, then changes them there with no restart; each change is audited,
  a retention change with the value it replaced. Saving a shorter period first shows how many
  raw messages and readings the next prune deletes. Users who chose their own unit keep it.
  `GET`, `POST /api/v1/site/units-retention/import`, `GET
  /api/v1/site/units-retention/impact`; `units` and `retention` in `PATCH
  /api/v1/site/settings`.
- **Set a device's label in zbui** ([spec](docs/specs/device-labels.md),
  [ADR-0024](docs/adr/0024-device-labels-in-zbui.md)). On a device's page an admin sets the name
  zbui shows for it, or clears it to show its Zigbee2MQTT name; a label now survives a rename.
  Moving device settings into zbui copies the labels in `config/zbui.yaml`, and an install that
  already moved them copies them once at its next start. `label` on `PATCH
  /api/v1/devices/{id}/settings`, and `stored_label` on each device.
- **Manage users in zbui** ([spec](docs/specs/users-in-zbui.md),
  [ADR-0025](docs/adr/0025-pomerium-config-rendered-by-its-own-container.md)). **Admin → Users**
  moves viewers and operators, once and one-way, from `auth.users` in `config/zbui.yaml` into
  zbui's database; admins stay in the file. From then on admins add and remove users and change
  their roles with no restart: adding someone or raising them to operator is confirmed first,
  every change is audited, and the list shows who added and last changed each user. A removed
  user is refused at once. A new `pomerium-render` service rewrites Pomerium's config from the
  list within seconds. `GET`/`POST /api/v1/users`, `PATCH`/`DELETE /api/v1/users?email=`,
  `GET`/`POST /api/v1/users/import`, and `users_source` in `GET /api/v1/site`. After
  upgrading, run `./zbui build` before `./zbui up`: the new service runs the app image's
  `zbui render-pomerium`, which an older image lacks.
- **A chart line's color** ([spec](docs/specs/chart-line-colors.md)). In a chart panel's editor
  an admin gives a line one of the palette's eight colors, by name, or leaves it on Automatic
  (the color of its position, as before). A line whose color an earlier line has is drawn
  dashed. `color` on a panel's lines in the API and in `config/zbui.yaml`.
- **Choose what a device's card shows** ([spec](docs/specs/card-properties.md)). On a device's
  page an admin picks up to four readings for its card, in order, or leaves it on Automatic.
  Any reading the device publishes as a number, on/off or choice can be picked, diagnostic and
  derived ones included. Needs device settings managed in zbui. `card_properties` on `PATCH
  /api/v1/devices/{id}/settings` and on each device.
- **Name the site and set its time zone in zbui** ([spec](docs/specs/site-area.md)). Under
  **Admin → Site**, an admin moves the name and time zone from `config/zbui.yaml` into zbui
  with a one-way switch, then changes them there: open pages' titles and times, notifications
  and the app's manifest follow at once, and each change is audited. An installed app shows
  the new name when its platform next reads the manifest.
  `GET`, `POST /api/v1/site/import`; `site` in `PATCH /api/v1/site/settings`.
- **Alerts per device** ([spec](docs/specs/alerts-per-device.md)). On a device's page an admin
  gives it its own setting of a rule (on or off, and its own levels) or of a built-in alert (on
  or off, severity, and battery-low's percent), in place of the site's, or turns every alert
  off for it while it stays on the dashboard. Changes apply at once and are audited.
  `GET`, `PATCH /api/v1/devices/{id}/alerts`, and `PUT`, `DELETE
  /api/v1/devices/{id}/alerts/{rule_id}`.
- **Acknowledge an alert for everyone** ([spec](docs/specs/alerts-ack.md)). On the Alerts page
  an operator acknowledges a firing alert until it clears or for 1 hour, 4 hours or a day: its
  reminders stop for every user, and an escalation below critical is shown but not pushed. An
  escalation to critical or the alert ending ends the acknowledgement, and when its time runs
  out a reminder goes out. The alert shows when it was acknowledged, and by whom on a site with
  more than one user; any operator can withdraw it, and both are audited.
  `POST /api/v1/alerts/ack` and `/api/v1/alerts/unack`, and an `alert-ack` live event.
- **Manage alerts in zbui** ([spec](docs/specs/alerts-switch.md)). **Admin → Alerts** moves
  alert rules, the built-in offline, stale and battery-low alerts, the default repeat and the
  notification cap, once and one-way, from `alerts` in `config/zbui.yaml` into zbui's database.
  From then on admins add, edit and delete rules, and turn each built-in alert on or off with
  its severity, with no restart; every change is audited. A rule has info, warning and critical
  levels, each on or off with its own value: an alert escalates and eases between them, and
  push and the Alerts page show its level. `GET`/`PATCH /api/v1/alerts/settings`,
  `/api/v1/alerts/import` and `POST`/`PUT`/`DELETE /api/v1/alert-rules`.
- **Site defaults for each user's preferences, and the installed app's description and color**
  ([spec](docs/specs/site-settings.md)). **Admin → Site** sets the notification and display
  preferences a user gets until they choose their own, and the description and theme color
  the installed app shows. A change applies at once, open pages included, and each changed
  value is audited with who made it. The upgrade removes, from saved preferences, the values
  that equal the built-in defaults, so the site's defaults reach them; nothing a user sees
  changes at the upgrade. Saving preferences now stores only what was sent. The web app
  manifest is served by the app, named after the site. `GET`/`PATCH /api/v1/site/settings`.
- **Turn device control, pairing and metrics on and off in zbui**
  ([spec](docs/specs/features-switch.md)). **Admin → Features** moves them, once and one-way,
  from `features` in `config/zbui.yaml` and `ZBUI_METRICS_ENABLED` into zbui's database. From
  then on admins switch each on and off there, with no restart; turning control or pairing on
  asks first, and each shows who last changed it. `GET`/`PATCH /api/v1/features` and
  `/api/v1/features/import`.
- **Your own preferences on Settings** ([spec](docs/specs/user-prefs.md)). Mute alert rules and
  locations (a muted location includes the locations inside it); choose whether critical alerts
  stay on screen until dismissed; pick a theme (system, light or dark) and a 12- or 24-hour
  clock, which the charts' time axes follow too. The time range on the dashboard, location and
  device pages starts where you last left it, in every browser you sign in on.
  `PATCH /api/v1/me/preferences` changes only the keys it is sent, and
  `GET /api/v1/alert-rules` lists the rules a user can mute.
- **App settings in `.env`** ([spec](docs/specs/env-passthrough.md)). `./zbui setup` now passes
  `ZBUI_LOG_LEVEL`, `ZBUI_METRICS_ENABLED`, `ZBUI_API_DOCS_ENABLED`,
  `ZBUI_COMMAND_RESEND_AFTER` and `ZBUI_COMMAND_MAX_SENDS` to the app, and the settings of the
  `jwt-header` and `lan-only` verifiers (`ZBUI_AUTH_JWKS_URL`, `ZBUI_AUTH_AUDIENCE`,
  `ZBUI_AUTH_ISSUER`, `ZBUI_AUTH_JWT_HEADER`, `ZBUI_AUTH_EMAIL_CLAIM`, `ZBUI_AUTH_ALGORITHMS`,
  `ZBUI_AUTH_LAN_CIDRS`, `ZBUI_AUTH_LAN_EMAIL`); before, they reached the app only by editing
  `compose.yaml`. Setup checks each one and refuses a setting for a verifier that is not in
  use. `jwt-header` needs an `https://` key set URL and an audience; lan-only networks must be
  private; algorithms must be asymmetric. The app refuses a bad log level, network or
  algorithm at start too. After upgrading, run `./zbui build` before `./zbui up`: setup runs
  the installed image.
- **Device commands are tracked until applied** ([spec](docs/specs/command-tracking.md), phase 1
  of ADR-0023). With `features.control` on, a command for an absolute value stays pending until
  a state message from the device carries it; zbui sends it again every 15 s, three sends in
  all, then reports it as not confirmed. The device page shows each control's latest command
  ("Turning off, waiting for the device (send 2 of 3).", "Applied." or "Not confirmed: ..."),
  replacing "Command sent; waiting for the device to confirm." `GET /api/v1/commands` lists
  pending and recently ended commands, and the `command` event carries each change.
  `ZBUI_COMMAND_RESEND_AFTER` and `ZBUI_COMMAND_MAX_SENDS` change the two numbers. Commands
  live in memory: a restart of zbui forgets them.
- **Re-interview** and **Reconfigure** for admins, on a device's page and in its **Set up**
  panel ([spec](docs/specs/z2m-maintenance.md), phase 3 of ADR-0022), with or without
  `features.pairing`. Each asks Zigbee2MQTT to interview or configure the device again and
  answers at once; zbui keeps track of the request until Zigbee2MQTT answers or 10 minutes
  pass ([spec](docs/specs/maintenance-tracking.md)). The device's row in **Set up devices**
  shows it while it runs and how it ended, the device page how it ended, and a second request
  for the device is refused until the first ends. **Pair devices** now
  lists only devices that join, not every device that is interviewed. The `zbui` MQTT user may
  now write `bridge/request/device/interview` and `bridge/request/device/configure`; after
  upgrading, run `./zbui build` then `./zbui up` so Mosquitto reads the new ACL. The simulator
  answers both requests.
- **Set up devices** on the Administration page ([spec](docs/specs/device-adoption.md), phase 2
  of ADR-0022) lists each device Zigbee2MQTT still names by its IEEE address and, while
  locations are managed in zbui, each device without a location. Its **Set up** button opens a
  panel with the device's rename and, while each is managed in zbui, its location and settings;
  hiding a device there stays on the page. The simulator names a joined device by its IEEE
  address, takes either name in `./zbui sim`, and answers a rename (#56).
- Dew point and absolute humidity (ADR-0020): every device whose Zigbee2MQTT definition reports
  temperature in °C and humidity in % gets an extra chart on its page, showing dew point and
  switchable to absolute humidity. Both are computed as readings arrive and stored, and a
  migration fills in history from stored readings. The first start after upgrading waits for
  it: for each such device with a year of one-minute readings, about 15 s on SQLite and about
  110 s on TimescaleDB. If it runs past about 90 seconds, Docker shows the container unhealthy
  until it ends.
- Device settings managed from the UI (phase 1 of ADR-0018): admins open **Admin → Device
  settings → Manage device settings in zbui**, a one-way switch that copies each device's
  `hidden` and `stale_after`, and the top-level `panels`, from `config/zbui.yaml` into the
  database. From then on admins hide a device and set its stale-after from the device page,
  add, edit, reorder and remove panels under **Admin → Edit panels**, and unhide devices under
  **Admin → Device settings**; the file no longer sets those three keys. Hiding a device now
  also returns its active offline, stale and battery alerts to ok, though a battery alert can
  fire again on the hidden device's next reading (#73).
- Locations managed from the UI (ADR-0017): admins open **Admin → Locations → Manage
  locations in zbui**, a one-way switch that copies `locations` and each device's `location`
  from `config/zbui.yaml` into the database. From then on admins add, rename, re-parent,
  reorder and delete locations there, and set each device's location from its page; the file no
  longer sets them, and alert rules still name location ids from it. Push muting now matches
  a location by id, so renaming a location keeps it muted.
- Pairing from the UI (ADR-0015), off by default: with `features.pairing: true`, admins open
  permit join from **Admin → Pair devices** (up to 254 s, optionally through one router), see
  devices join and finish their interview, and remove a device from its page, with a force
  remove for one that does not answer. The `zbui` MQTT user may now write
  `bridge/request/permit_join` and `bridge/request/device/remove`; after upgrading, `./zbui build`
  then `./zbui up` regenerates the ACL and recreates Mosquitto with it. The simulator answers both
  requests, and `./zbui sim join SEED MODEL` fakes a device joining.
- `ZBUI_TLS=proxy`: run behind a reverse proxy container that already serves 80/443 on the host,
  over a shared Docker network, with the `compose.proxy.yaml` overlay. `./zbui` now ignores a
  `COMPOSE_FILE` set in the shell; `.env` decides.
- Architecture document and ADRs 0000–0014.
- App: MQTT ingest of Zigbee2MQTT topics, device catalog from `bridge/devices` exposes,
  storage on SQLite or PostgreSQL/TimescaleDB, hourly rollups and retention, alert engine
  (threshold with hold and hysteresis, offline, stale, low battery, reminders, per-user rate
  limit), Web Push with VAPID, REST API under `/api/v1` with OpenAPI 3.1 and RFC 9457 errors,
  Server-Sent Events, health and Prometheus endpoints.
- Auth: Pomerium JWT assertion verification via JWKS, generic signed-JWT verifier, LAN-only
  mode, allowlist re-check in the app, CSRF protection, security headers.
- PWA: Svelte 5 frontend with dashboard, device history charts, alerts, settings and push opt-in.
- Simulator for development with fault injection.
- `./zbui` CLI and idempotent `setup` that generates secrets and renders the Mosquitto,
  Zigbee2MQTT and Pomerium configuration.
- Docs: hardware-day runbook, IdP guides, exposure options, local TLS.
- Panels (ADR-0014): configured views shown on a location, each with its own endpoints under
  `/api/v1/panels/{panel_id}/`.
- Chart panels (`kind: chart`, docs/specs/chart-panel.md): one chart comparing devices on a
  location's page, with up to 16 lines of any numeric properties (two units at most, on left
  and right axes) and the running periods of up to 8 designated appliances shaded behind them
  (`GET /api/v1/panels/{id}/chart`).
- Device designations: a device can say what it supplies. The first type is
  `powered_appliance` (a name, a property and a threshold), such as the heater on a
  power-metering plug, which a chart panel then shades while it runs. Set it under
  `devices.<name>.designation` or, after the device settings switch, on the device's page.
- Rename a device from its page (admins, ADR-0016): zbui asks Zigbee2MQTT to rename it, so the
  new friendly name replaces the IEEE address in Zigbee2MQTT, its MQTT topics and zbui (unless
  `devices.<IEEE>.label` is set). The form lists config entries that use the old name. The
  `zbui` MQTT user can now publish `zigbee2mqtt/bridge/request/device/rename`; after upgrading,
  run `./zbui build` then `./zbui up` so Mosquitto reads the new ACL.

### Changed
- **The installed app's default description names no radio**
  ([spec](docs/specs/readme-presentation.md), [#276](https://github.com/sjlxndr/sensable/issues/276)).
  It is now "Sensor monitoring and alerts". A site that stored its branding keeps its own
  description, and saving only the theme color under **Admin → Site** stored the old default
  with it. To use the new default there, enter it as the description.
- **Setup refuses a Zigbee2MQTT base topic that would widen the broker's access**
  ([spec](docs/specs/hardening-items.md), [#265](https://github.com/sjlxndr/sensable/issues/265)).
  `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` must be `/`-separated levels of ASCII letters, digits, `.`,
  `_` and `-`; an MQTT wildcard, a `$` topic, an empty level, whitespace or an empty value now
  fails setup and `./sensable check`, naming the key.
- **The app refuses `jwt-header` without an audience** ([#265](https://github.com/sjlxndr/sensable/issues/265)).
  Setup already required `SENSABLE_AUTH_AUDIENCE`; a `data/app.env` written without setup now
  stops the app at start rather than running with no audience check. The issuer stays optional.
- **Every service has a memory limit, and TimescaleDB's memory fits its limit**
  ([spec](docs/specs/resource-limits.md), [#256](https://github.com/sjlxndr/sensable/issues/256)).
  A container that outgrows its limit is restarted rather than starving the host, where the
  kernel supports memory limits (`docker info` warns when it does not). Postgres gets its memory
  and worker settings on the command line, so they hold for a database created on any host.
  `compose.yaml` says how to raise a limit.
- **The README calls a Raspberry Pi untested.** It should work, but nothing builds or tests the
  stack on arm64 yet ([#294](https://github.com/sjlxndr/sensable/issues/294)).
- **The images build from locked dependencies.** The app's and the simulator's Python packages are
  pinned, with hashes, in `app/requirements.txt` and `simulator/requirements.txt`; the image build
  installs only those files, as wheels, and the local suite audits them. Every image the stack,
  the builds and the tests pull is pinned by digest. A dependency change now needs `make lock`
  ([#254](https://github.com/sjlxndr/sensable/issues/254)).
- **The README says the first start builds the app image**, which takes longer than later
  starts, and lists Docker Engine 23 or later (BuildKit) among the requirements. No prebuilt
  image is published yet ([#255](https://github.com/sjlxndr/sensable/issues/255)).
- **Setup prepares each enabled transport** ([spec](docs/specs/transports.md), phase 2c).
  Zigbee2MQTT's Mosquitto user, ACL, Pomerium route, certificate name and `data/z2m/` files are
  written only with `zigbee2mqtt` in `SENSABLE_TRANSPORTS`, and its `.env` keys are renamed
  under its own prefix: `SENSABLE_MQTT_BASE_TOPIC`, every `SENSABLE_ZIGBEE_*` and
  `SENSABLE_Z2M_*` key, and `SENSABLE_SERIAL_GID` become `SENSABLE_ZIGBEE2MQTT_*` (for example
  `SENSABLE_ZIGBEE2MQTT_CHANNEL`, `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`,
  `SENSABLE_ZIGBEE2MQTT_SERIAL_GID`), and `SENSABLE_ZIGBEE2MQTT_MAX_DEVICES` sets the device cap.
  Setup and `./sensable check` now refuse a `SENSABLE_*` key in `.env` that nothing reads, a
  transport that is not installed, and the `zigbee` profile without `zigbee2mqtt` enabled.
  `./sensable check` runs every validation setup runs and writes nothing; `sensable
  check-config` is gone. `./sensable` takes `SENSABLE_IMAGE` and `SENSABLE_VERSION` from `.env`
  as Compose does, and `./sensable pair` uses the base topic setup wrote (#150). The app's MQTT
  password moves to `secrets/transports/mosquitto.txt`. To upgrade: rename the keys above in
  `.env`, run `./sensable build`, then `./sensable up`, and delete `secrets/mqtt_sensable.txt`.
- **Calculated values say so** ([spec](docs/specs/derived-humidity.md), Calculated marker). A
  value Sensable calculates, such as dew point and absolute humidity, reads "Dew point
  (calculated)" in its chart heading, under Current values and on a device's card when chosen
  for it, with "(calculated)" in regular weight.
- **Zigbee2MQTT is one transport among others** ([spec](docs/specs/transports.md), phase 2a).
  The app connects to each transport named in `SENSABLE_TRANSPORTS` (comma-separated in `.env`)
  over its own MQTT connection, and to none when it is unset. Zigbee2MQTT's pairing, re-interview,
  reconfigure and their routes, its rename and remove, and its status move into its own folder;
  with it not enabled the UI shows none of them, and its devices keep their readings while
  commands, settings, rename, remove and raw messages answer 409. The API changes:
  `/bridge/permit-join` is `/transports/zigbee2mqtt/permit-join`; `/devices/{id}/interview`,
  `/devices/{id}/configure` and `/maintenance` move under `/transports/zigbee2mqtt/`; `GET /site`
  answers `transports`, one entry per enabled transport, in place of `bridge`, and the `bridge`
  live event is now `transport`; each device has `transport`; a command's answer has no `topic`.
  `sensable_mqtt_messages_total` gains a `transport` label and loses its `invalid` kind; dropped
  messages and events are counted in `sensable_transport_dropped_total`. Rule references by
  sensor name are stored as the sensor's ID (#208); a malformed Zigbee2MQTT device list entry is
  skipped and logged (#209); after a restart, a name a removed and a listed device share reaches
  the listed one (#210).
  To move an existing install over, once: add `SENSABLE_TRANSPORTS=zigbee2mqtt` to `.env`, then
  `./sensable build` and `./sensable up`.
- **Device IDs carry their network** ([spec](docs/specs/transports.md), phase 1,
  [ADR-0030](docs/adr/0030-namespaced-device-ids-and-layered-property-specs.md)). A Zigbee
  device's ID is `zigbee:<IEEE address>` (`zigbee:unknown-<hash>` before Zigbee2MQTT lists it),
  in the API, its URLs (`/devices/zigbee%3A0x...`), the live events and push notifications; the
  pairing event's `ieee_address` is now `device`, holding the ID. The database is rewritten on
  start-up by one migration; the audit log's details and past alert texts keep the addresses
  they were written with. A device reference in `config/sensable.yaml` (a `devices` key, a panel's
  or a rule's `device`) resolves as an ID first, then as a friendly name; a friendly name two
  devices share names neither, and each reference in a section the file still sets that names
  no device is logged at start-up.
  To move an existing install over, once: in `config/sensable.yaml`, write each bare IEEE address
  that names a device whose friendly name is something else as `zigbee:<address>` (an address
  that is still the device's friendly name keeps working), then restart; the start-up log lists
  any missed. The migration rewrites every stored reading in one transaction, so the first start
  takes longer on a large install, and on TimescaleDB it needs free disk for the decompressed
  chunks while it runs. The migration rewrites the device IDs the app reads into a form the
  older version cannot read, so it is forward-only: while still on the older version, stop the
  stack (`./sensable down`) and run `./sensable backup`, since that version's backup copies the
  database files without pausing the database; to go back, restore that backup with the older
  version. Upgrade across it with `./sensable build` then `./sensable up`, not blue/green: every
  image that can run as a blue/green color already includes it, so `cutover` never crosses it.
- **zbui is now Sensable** ([ADR-0028](docs/adr/0028-rename-to-sensable.md),
  [spec](docs/specs/transports.md), phase 0). The CLI is `./sensable`, the Python package
  `sensable`, the image `sensable`, the environment prefix `SENSABLE_` (the simulator's
  `SENSABLE_SIM_`), the site config `config/sensable.yaml`, the SQLite file `/data/sensable.db`,
  the MQTT user `sensable`, the metrics `sensable_*` and the UI's default name "Sensable". The
  default domain is `sensable.localhost`. The TimescaleDB role and database are settings,
  `SENSABLE_POSTGRES_USER` and `SENSABLE_POSTGRES_DB`, `sensable` unless set. Nothing reads the
  old names. To move an existing install over, once:
  1. Stop the stack (`./zbui down`), and take a backup (`./zbui backup`).
  2. Pull the release; rename `config/zbui.yaml` to `config/sensable.yaml`; with SQLite, rename
     `data/app/zbui.db` to `data/app/sensable.db`, and its `-wal` and `-shm` files with it if a
     clean stop left any; rename each `ZBUI_` key in `.env` to `SENSABLE_`, and each `ZBSIM_` key
     to `SENSABLE_SIM_`. Once the release is pulled, git no longer ignores `config/zbui.yaml`, so
     rename it straight away. With no `ZBUI_DOMAIN` in `.env`, set
     `SENSABLE_DOMAIN=zbui.localhost` to keep the old domain (and the local CA that covers it).
  3. With `SENSABLE_TLS=proxy`: the stack's alias on the shared network becomes
     `sensable-pomerium`, so point the host's reverse proxy at it; and with no
     `SENSABLE_PROXY_NETWORK` set, the network's default name becomes `sensable-proxy`, which is
     external, so create it (`docker network create sensable-proxy`) and attach the reverse proxy
     to it, or set the variable to `zbui-proxy`.
  4. With TimescaleDB: set `SENSABLE_POSTGRES_USER=zbui` and `SENSABLE_POSTGRES_DB=zbui` in
     `.env`, since PostgreSQL ignores the environment on an existing data directory and the only
     superuser cannot rename itself.
  5. Rename the GitHub repo to `sjlxndr/sensable` and update the primary checkout's remote
     (`git remote set-url origin https://github.com/sjlxndr/sensable.git`).
  6. `./sensable up`: setup writes the new MQTT secret, the Mosquitto files and `data/app.env`.
  7. Delete `secrets/mqtt_zbui.txt`, which nothing reads now; point any metrics scraper's queries
     at the `sensable_*` names; and reload open tabs and the installed app, since a page still
     running the old code is refused on every change. A backup taken before the rename holds the
     old names: after restoring one, repeat step 2.
- **A powered appliance needs a device that supplies power**
  ([spec](docs/specs/designation-applies.md)). The Designation form appears only on a device that
  Zigbee2MQTT exposes a switch for, such as a plug or relay, and the server refuses a powered
  appliance on any other. A designation already stored on such a device keeps working and can
  be removed.
- **Device sections and the navigation** ([spec](docs/specs/devices-page.md)). Admins find
  **Pair devices**, **Set up devices** and **Device settings** on the Devices page rather than
  on the Administration page. On a wide screen the navigation sits in the top bar, so it stays
  in view; phones keep the bar at the bottom. The Settings page calls the browser that gets
  notifications a browser rather than a device (#165).
- **Admin → Locations lists each location on two lines**: its name, its id in square brackets and
  its parent, then its controls on a line of their own (ADR-0017, criterion 16).
- **Acknowledging an alert dismisses it from the home page** ([spec](docs/specs/alerts-ack.md)).
  An acknowledged alert leaves the banner, the device cards, the navigation badge and the tab
  title's count until its acknowledgement ends; the Alerts page still lists it.
- **A device with no location raises no alerts** ([spec](docs/specs/alerts-unplaced-devices.md)).
  While locations are managed in zbui, a device waiting for a location raises no built-in or
  rule alert, and its open alerts end without a notification, until an admin places it.
- `site.timezone` in `config/zbui.yaml` takes `UTC` or a zone name with a `/`, such as
  `America/Chicago`, as **Admin → Site** does. Other names, such as `GMT`, `EST` or `Factory`
  (which no browser can show), now fail `./zbui check`. The app ships the `tzdata` package, so
  every zone a browser lists is known.
- Setup no longer copies the time zone into its plan, which nothing read.
- The Admin page's Features, Device settings and Locations sections no longer repeat, once
  managed in zbui, that config/zbui.yaml stops setting them. The start-up warning still does.
- The home page draws each location's panels in place of its device cards; a location with no
  panels still shows its cards, and its page still lists every device. A panel may have no
  location (`location: null` in `config/zbui.yaml`, or "None (home page)" in the panel
  editor), and is then drawn at the top of the home page with no location heading. The
  editor's "Show panels of" select offers "Home page" first and starts there unless a location
  page's Edit panels link named a location, and the section for panels naming a
  location that does not exist is now "Panels with a missing location"
  ([spec](docs/specs/home-panels.md)).
- An Administration page for admins, **Admin** in the bottom navigation
  ([spec](docs/specs/admin-page.md), phase 1 of ADR-0022). Pair devices, Panels without a
  location, Device settings and Locations move there from Settings, and the panel editor moves
  there from each location page, with a "Show panels of" select; while device settings are
  managed in zbui, a location page links an admin to its panels there. Settings keeps each
  user's own settings and About.
- Panel kinds and designation types are add-ons, each in a folder of its own
  ([spec](docs/specs/kind-add-ons.md)); the chart and the powered appliance are the two there
  are. A stored panel whose kind is not installed is kept and listed with `installed: false`
  and no settings, its location says "This panel's kind, `<kind>`, is not installed.", and an
  admin can only remove or reorder it. A stored designation whose type is not installed reads
  as none. `GET /panels` answers a new `installed` field on every panel. The panel editor's list
  says "(unavailable)" rather than "(no line available)" for an unavailable panel, and the
  switch's note on panels copied without some entries names entries rather than compare series.
  An unknown panel or designation `kind`, in the API or `config/zbui.yaml`, now answers "Input
  should be one of the installed panel kinds: ..." (or designation types), and the panel's
  `settings`, or the designation's other fields, are no longer validated beside it. On
  `PUT /panels/{id}`, a malformed `settings` now answers 422 after the 409 "switch first" and
  the 404 rather than before them, and only once the other fields are valid.
- The local suite runs the storage tests on TimescaleDB only, no longer on plain PostgreSQL,
  and empties the tables between tests rather than rebuilding the schema
  (docs/specs/storage-test-reset.md).
- The local suite runs only gitleaks on a docs-only head, one whose every path that differs from
  `main` ends in `.md` and is outside `web/` (ADR-0019). It now needs `gh`, to fetch `main`.
- ruff no longer formats Python blocks inside Markdown files, since a docs-only head runs no lint.
- The local suite also scans every commit a head adds to `main` for secrets, not only the head's
  files, so a secret a later commit removed still fails the suite (ADR-0019, issue #81). It
  fetches the repository's whole history to do it.
- Chart panels replace on/off cycles panels, with no compatibility path: the `cycles` kind,
  its daily figures and compare series, the dashboard's panel summaries and the
  `/panels/{id}/summary`, `/cycles` and `/cycles/daily` routes are gone. Before upgrading,
  delete every `kind: cycles` entry from `panels:` in `config/zbui.yaml`, or the config fails
  to load; if the site has not switched device settings to zbui, replace each with a
  `designation` on the plug and a `kind: chart` panel shading it
  (`config/zbui.example.yaml` shows both). A site that has switched loses its cycles panels in
  the upgrade's migration: add a designation on the plug's page and a chart panel under
  **Admin → Edit panels**.
- Panels live on locations, not devices (docs/specs/location-panels.md): a top-level `panels:`
  list in `config/zbui.yaml`, each naming its `location` and holding its kind's fields under
  `settings`, including the device it reads. Each location has a page showing its panels before
  its devices. The device page shows no panels. `devices.<name>.panels` and the
  `/devices/{id}/panels...` routes are removed, with no compatibility path; panel routes are
  under `/api/v1/panels`. A `config/zbui.yaml` that still has `devices.<name>.panels` fails to
  load, even after the device settings switch: move each entry to `panels:` before upgrading.
- Every check runs locally (ADR-0019): `.github/local-suite` runs lint, tests, the storage tests
  on TimescaleDB, the dependency audits, gitleaks, the image build,
  grype and both e2e runs, and `merge-queue` runs it before each merge. GitHub Actions runs only
  `Attested`, on each push to `main`, which fails unless the merged head carries a `local-suite`
  success posted by the login in the `ATTESTED_BY` repository variable (ADR-0021). The e2e
  browser runs in a container on the stack's own network, so `make e2e` needs neither ports 80
  and 443 free nor Chromium and `certutil` on the host.
- Docs: the hardware-day runbook covers dongles with a CP210x bridge (`ttyUSB0`), a ModemManager
  rule keyed on the stick's serial number (a regular step 1 item, applied without replugging),
  probing the firmware without joining `dialout`, and pairing through the admin-only
  `z2m.<domain>` route. Exposure option C has you rename the proxy's own `pomerium` upstream
  before attaching the proxy to the shared network, and covers certificates and config reloads.
  The README covers rebuilding after `git pull`.
- Docker Compose 2.24 or later is required in every mode, not only `ZBUI_TLS=proxy`.
- `site.timezone` must be an IANA zone name; an unknown zone now fails config validation.
- History chart time axes show `site.timezone`, like the rest of the app, rather than the
  browser's zone.
- Dashboard device cards keep the "Seen, Battery, Link" line at the bottom of the card, so it
  lines up across cards in a row however many readings each card shows.

### Fixed
- **A stop runs the app's demotion** ([#256](https://github.com/sjlxndr/sensable/issues/256)).
  While a browser had the app open, the app never finished stopping, so Docker killed it after
  10 s without closing the database. A stop now ends the browsers' live-update streams at once,
  cancels any request still running after 5 s, and closes storage; the app has 30 s to stop and
  TimescaleDB 60 s.
- **The app waits for the database at start** (#259). While the database is not reachable yet
  (a first `up` with TimescaleDB, or a restart while it recovers), the app retries, logging each
  attempt, instead of exiting and restarting until the database is ready. A database that stays
  unreachable fails the start with the last error within about two and a half minutes, and any
  other error, such as a wrong password, fails it at once.
- **Push subscriptions reach only the browser push services**
  ([spec](docs/specs/push-endpoints.md)). A subscription's endpoint must be on FCM, Mozilla's,
  Apple's or Microsoft's push service, checked when it is added (422 otherwise) and again before
  each send, which no longer follows a redirect. Before, any signed-in user could register any
  `https` URL and have the app POST to it, reaching hosts on its networks. A stored subscription
  elsewhere is deleted at its next send, and each user keeps their 10 newest subscriptions.
- **Builds no longer send the site's secrets to Docker.** `.dockerignore` leaves out any `.env`
  or `.env.*` file but the examples, `secrets/`, `config/sensable.yaml`, `data/` and `backups/`,
  so building the app image no longer copies them to the Docker daemon or a remote builder. The
  Dockerfile copies none of the root ones; a `web/.env` or `web/.env.*` no longer reaches the web
  build that `COPY web/` runs.
- **lan-only no longer admits every request that reaches the stack**
  ([spec](docs/specs/lan-only-stack.md),
  [ADR-0033](docs/adr/0033-lan-only-behind-a-sign-in-free-pomerium.md)). Under lan-only, setup now
  renders a Pomerium config with no sign-in, replacing any earlier sign-in config, and refuses
  lan-only unless `SENSABLE_TLS=local`, both `SENSABLE_HTTPS_BIND` and `SENSABLE_HTTP_BIND` are a
  loopback or private address, and neither the `tunnel` profile nor the proxy overlay is in use.
  `SENSABLE_AUTH_LAN_CIDRS` is no longer accepted in `.env`: in the stack the app sees only the
  ingress, so the list could not narrow who is admitted. lan-only needs Docker Engine 28.3.3 or
  later ([docs/exposure.md](docs/exposure.md)).
- **Quick start:** the clone line names the repository, the example time zone is `UTC`, and
  `.env.example` and README agree that `./sensable up` runs setup.
- **`./sensable backup` copies a running stack consistently, and `restore` puts back only what a
  backup holds** ([spec](docs/specs/backup-restore.md), #245, #246). A backup copies the SQLite
  database through the running app with SQLite's online backup, and TimescaleDB through the running
  server with `pg_basebackup`, instead of tarring files the stack is still writing; Zigbee2MQTT
  stops only while `data/z2m` is copied. A restore refuses an archive holding anything outside
  `.env`, `config/sensable.yaml`, `secrets/` and `data/`, any link, device or special mode bit, or
  missing one of those four, before changing anything; it moves the current files to
  `backups/restore-previous-<timestamp>/` instead of extracting over them, takes no owner, special
  bit or group and other permission from the archive, and puts the previous files back if it fails
  or is interrupted.
- **A change shown a moment after a page loads no longer disappears**
  ([spec](docs/specs/reads-and-live-events.md), #194, #190, #227). A list the page reads again when
  its live connection opens could put back what it held before a change that arrived meanwhile: a
  re-interview, firmware check or command just sent vanished from the page until its next update,
  "Joining open" did not show until the transport's next update, and a device's reading,
  online state or firmware status went back to the older one until the device's next report. A
  read now keeps what changed while it was in flight.
- The About card under Settings spaces its **Transports** heading away from the version above it,
  sets each transport's name a step below that heading, and lines up its values in one column.
- On a device page, switching a control other than the first asks about that control ("Turn
  Metering only mode on for Plug 1?"), not about the device. The automation rules form lays its
  fields out in labeled rows with room between them.
- **Turning pairing off closes an open join window**
  ([spec](docs/specs/pairing-off-closes-window.md), #156). Switching pairing off under Admin →
  Features also tells Zigbee2MQTT to stop letting devices join, rather than leaving a window
  open for up to 254 seconds. The close is in the audit log as `bridge.permit_join` by `zbui`.
- A change to the bridge, such as joining opening, made while a page was still loading was not
  shown until the page reloaded: the live stream now reads the site again when it first opens
  ([#168](https://github.com/sjlxndr/zbui/issues/168)).
- Turning the offline alert on, for the site or for one device, now raises it at once for a
  device that is already offline, rather than at the device's next availability message
  ([#161](https://github.com/sjlxndr/zbui/issues/161)).
- The app image installs Debian's updates when it is built, so it no longer ships the base
  image's OpenSSL 3.5.9 with its fixed high-severity vulnerabilities.
- Muted rules and locations, which the API accepted, had no control in the UI (plan item X3).
- `ZBUI_AUTH_VERIFIER=jwt-header` can start: setup had no way to give the app the key set URL
  it needs (#147). Setup also refuses a misspelled `ZBUI_AUTH_VERIFIER` rather than leaving the
  app to fail at start.
- An image or install that resolved `opentelemetry-api` 1.46 answered 500 to every request:
  FastAPI 0.165.1's request telemetry cannot use it (#152). FastAPI 0.167 or later is now
  required, which works with it; rebuild such an image with `./sensable build`.
- A device command whose MQTT publish fails partway answers 503, as one sent while MQTT is
  disconnected does, rather than 500. Its audit entry is written before it is sent, so a command
  that cannot be audited fails without being sent (#142).
- Renaming a device from its **Set up** panel under **Admin → Set up devices** keeps focus on
  its **Rename** button when the new name moves the device's row in the list (#128).
- Charts redraw in the new colors when the system switches between light and dark while a page
  is open, rather than keeping the old scheme's axis and line colors until a reload (#97).
- A device chart's 24-hour range now reaches the present for a sensor that reports more often
  than every 4 seconds: when a raw window holds more readings than the chart asks for, it is
  drawn hourly, as a chart panel already did (#122). Drawn hourly, it no longer extends with
  each live reading, as the 7-day range already did not.
- **Sign in** on the "Your session has expired." banner signs in again from the home page. The
  app's service worker answered its reload with the page it had saved, so the banner
  came back until a force reload.
- A device's **Stale after** field keeps what an admin has typed but not yet saved when the
  device list reloads, as after a setting is saved in another tab
  ([#93](https://github.com/sjlxndr/zbui/issues/93)). It went back to the stored value.
- The device page's 1-year chart now covers the whole year
  ([#88](https://github.com/sjlxndr/zbui/issues/88)). It showed only the last 5,000 hours, about
  208 days. Charts now ask for up to 20,000 points, so a 24-hour chart stops short of now only
  for a sensor reporting more often than about every 4.3 seconds, rather than every 17.3.
- `./zbui setup` no longer puts `ZBUI_HTTPS_PORT` into `ZBUI_PUBLIC_URL`
  ([#82](https://github.com/sjlxndr/zbui/issues/82)). The port is only the host port Pomerium is
  published on, and browsers always use 443. Behind a router forwarding the public 443 to
  another host port, the app refused every change made in the UI, since the browser's origin
  carried no port. Browsing to the host port directly is not supported: sign-in already failed
  there.
- `config/zbui.yaml` refuses an alert rule whose id is `offline`, `stale` or `battery-low`,
  given as `id` or as the slug of its name, such as "Battery low"
  ([#117](https://github.com/sjlxndr/zbui/issues/117)). Such a rule shared each device's alert
  with the built-in rule of that id, so the two could resolve each other's alerts. A site
  config holding one now fails to load, with a message naming the reserved ids; rename the
  rule.
- Turning off a built-in alert in `config/zbui.yaml` returns its open alerts to ok at the next
  start, rather than leaving them firing with reminders
  ([#115](https://github.com/sjlxndr/zbui/issues/115)): offline alerts with
  `alerts.defaults.offline: false`, battery-low alerts with `battery_low: null`, and the stale
  alerts of devices with no stale-after of their own with `stale_after: null` or `0s`. Removing
  a device's own stale-after on its page, on a site with no default, now returns its stale
  alert to ok at once.
- A hidden battery device no longer raises battery-low alerts
  ([#73](https://github.com/sjlxndr/zbui/issues/73)). A start now returns to ok the open alerts
  of a device hidden in `config/zbui.yaml`, and each alert of a rule that no longer matches its
  device, as the same change made in the UI does: a firing one is resolved and pushed as each
  user's push settings allow. The first start after upgrading does this for any alerts left
  open this way.
- The device-settings switch names a chart line's or a designation's property it refuses with
  one `property:` rather than two
  ([#104](https://github.com/sjlxndr/zbui/issues/104)).
- In `ZBUI_TLS=local` mode, setup replaces the local CA when it does not cover the certificate's
  names, such as after a `ZBUI_DOMAIN` change, and says to trust the new one; a new CA also covers
  auth, Zigbee2MQTT and extra names outside `ZBUI_DOMAIN`. Before, the certificate failed
  verification against the CA's name constraints ([#44](https://github.com/sjlxndr/zbui/issues/44)).
- The interactive API docs at `/api/v1/docs` are off unless `ZBUI_API_DOCS_ENABLED=true`, which
  is for development only. They showed a blank page in every deployment, because the CSP
  blocked Swagger UI's scripts. The **Settings → About** link now opens
  `/api/v1/openapi.json`.
- `./zbui` refuses a missing Docker Compose or one older than 2.24 with a message naming 2.24, and
  the version it found when there is one, instead of every command failing on a schema error
  ([#51](https://github.com/sjlxndr/zbui/issues/51)).
- A rename or a Zigbee2MQTT restart no longer resolves a firing "No recent data" alert, and
  neither does a zbui restart or reconnect for a device with Zigbee2MQTT's `retain` option: zbui
  ignores state that Zigbee2MQTT only republishes, with an unchanged `last_seen` and values, and
  counts it as `republished` in `zbui_mqtt_messages_total`
  ([#54](https://github.com/sjlxndr/zbui/issues/54)).
- `./zbui up` applies a changed `.env` or `config/zbui.yaml` to a running stack: Pomerium reloads
  its routes, policies, IdP settings and certificate in place, and the app and Mosquitto are
  recreated when a file they read at start changes
  ([#42](https://github.com/sjlxndr/zbui/issues/42),
  [#48](https://github.com/sjlxndr/zbui/issues/48),
  [#49](https://github.com/sjlxndr/zbui/issues/49)). A `ZBUI_TLS` change still takes
  `./zbui restart pomerium` ([#69](https://github.com/sjlxndr/zbui/issues/69)). After
  upgrading, run `./zbui build` before `./zbui up`, since setup runs inside the app image; that
  first `up` recreates `pomerium`, `app` and `mosquitto` once.

### Security
- **Secrets kept from other users of the host** ([spec](docs/specs/hardening-items.md),
  [#265](https://github.com/sjlxndr/sensable/issues/265)).
  - Setup makes `.env` readable by its owner alone (0600), and `./sensable check` warns when it
    is not.
  - The Cloudflare tunnel token reaches cloudflared as a file setup writes,
    `secrets/cloudflare_tunnel_token.txt`, so `docker inspect` no longer shows it. A new token in
    `.env` recreates cloudflared at the next `./sensable up`.
  - The broker's healthcheck and `./sensable pair` hand the MQTT password to the client on stdin,
    so `ps` no longer shows it.

  After upgrading, run `./sensable build` before `./sensable up`: setup runs inside the app image,
  and in tunnel mode `up` fails until the new setup has written the token file. That first `up`
  recreates `app`, `mosquitto` and, in tunnel mode, `cloudflared` once.
- **Pomerium's signing keys are fetched by its Docker name** in tunnel and proxy modes
  ([#265](https://github.com/sjlxndr/sensable/issues/265)). The app fetched them over plain HTTP
  from the public domain name, which reached Pomerium only through a Docker network alias; with
  Pomerium stopped, the name went to the host's DNS. It now asks for `http://pomerium`, a name
  public DNS does not answer.
- **The development-only API docs page loads a pinned Swagger UI** (5.36.0) with integrity
  hashes, so a changed file on the CDN is refused by the browser
  ([#265](https://github.com/sjlxndr/sensable/issues/265)).
