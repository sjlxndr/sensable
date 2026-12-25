# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.5.1] - 2026-12-25

### Changed

- **Updated dependencies.** The app's Python packages: fastapi 0.168.3, urllib3 2.8.1,
  prometheus-client 0.27.0, opentelemetry-api 1.46.2 and http-ece 1.2.3. The images: Pomerium
  nonroot-v0.34.4, cloudflared 2026.12.2, and a newer Node 26 base for the web build. Build
  tools: vite 8.4.5, svelte-check 4.8.1 and prettier 3.10.3.

## [0.5.0] - 2026-12-24

### Changed

- **The app image's version comes from the checkout, not `.env`.** With
  `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable`, `./sensable` pulls and runs the image for the release
  tag the checkout is at (`git checkout v0.5.0` runs `0.5.0`), and refuses to run off a release
  tag. Delete any `SENSABLE_VERSION`, `SENSABLE_VERSION_BLUE` or `SENSABLE_VERSION_GREEN` line
  from `.env`, whether the install pulls or builds: `./sensable` now stops until they are gone.
  With the published image, `docker compose` run by hand needs `SENSABLE_VERSION` in its shell,
  and going back to 0.4.0 or earlier needs `SENSABLE_VERSION=<that version>` before each
  `./sensable` command there, since those releases read it
  ([spec](docs/specs/version-from-checkout.md)).

## [0.4.0] - 2026-12-24

### Added

- **Readings under a chart's reticle.** Pointing at a chart panel's plot, or tapping it, shows a
  table under the chart with each line's nearest point: its time and value. The line under the
  reticle is bold. Moving the mouse off the chart, clicking or tapping a control elsewhere, or
  switching away from the page hides the table and the reticle ([spec](docs/specs/chart-panel-readout.md)).

## [0.3.0] - 2026-12-19

### Added

- **Generic devices over MQTT.** A second transport, `generic`, takes devices that ESPHome,
  Tasmota or a homemade gateway publish in Sensable's own JSON schema: a device appears on its
  first message, and an optional retained `meta` message names it and describes its properties,
  checked as an admin's override is. Commands and settings reach it on `<base>/<id>/set`. Enable
  it by adding `generic` to `SENSABLE_TRANSPORTS`; `./sensable setup` then creates the Mosquitto
  user `generic`, whose password is in `secrets/mqtt_generic.txt`. Devices on your network reach
  the broker through a new overlay, `compose.generic-lan.yaml`, which publishes plain MQTT on
  `SENSABLE_GENERIC_MQTT_BIND`; passwords then cross the network unencrypted. The simulator
  publishes three generic devices in the dev stack ([docs/transports/generic.md](docs/transports/generic.md),
  [spec](docs/specs/transports.md) phase 3a, [ADR-0036](docs/adr/0036-mqtt-on-the-network-for-generic-gateways.md)).
- **Release images are scanned.** Each release run scans the amd64 and arm64 images for known
  vulnerabilities before tagging them, and stops on a High or Critical that has a fix; the run's
  summary counts the rest, and its report artifact lists every match
  ([spec](docs/specs/release-image-scan.md), #354).

## [0.2.0] - 2026-12-18

### Added

- **Prebuilt images.** Each release tag now publishes the app image for amd64 and arm64 as
  `ghcr.io/sjlxndr/sensable:<version>`, with a provenance attestation. An install opts in by
  setting `SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable` and `SENSABLE_VERSION` in `.env`, in a
  checkout of that release's tag; `setup` and `standup` then pull rather than build
  ([spec](docs/specs/release-images.md), #279).
- **The app's icon, set by an admin.** Under **Admin → Site → App icon**, an admin picks one image;
  the page draws the four sizes the installed app needs, and the manifest and the Apple touch icon
  use them. **Use the built-in icon** puts the shipped one back ([spec](docs/specs/app-icons.md),
  #166).
- **A push when pairing opens.** When Zigbee2MQTT starts letting new devices join, from Sensable,
  its own frontend or `./sensable pair`, every admin with push on and a subscribed browser gets a
  notification, except the admin who opened it from Sensable ([spec](docs/specs/pairing-push.md), #58).
- **The site's location from this device.** In Site settings, "Use this device's location" fills
  in the latitude and longitude that sunrise and sunset events need, rounded to about 1 km, for an
  admin to check and save. The app's pages may now ask the browser for location; the browser
  still asks first ([spec](docs/specs/site-location-from-browser.md), #318).
- **A backup before a migration.** `./sensable cutover` runs `./sensable backup` first when the
  new version will migrate the database, or it cannot tell, so a migration found wrong later can
  be undone with `restore`. `SENSABLE_CUTOVER_BACKUP=0` skips it
  ([spec](docs/specs/cutover-backup.md)).
- **The old version's image is kept.** `./sensable standup` tags the image the running color uses
  as `sensable:local-previous` (by default) before it builds, so going back after a wrong
  migration is `restore`, a `docker tag` and `up`, with no rebuild
  ([spec](docs/specs/standup-keeps-previous-image.md), #343).
- **Device kinds.** Admins add kinds such as Light on the Administration page and give one to any
  device that reports a number or an on/off value, bulbs included, from its Designation. Charts
  shade the periods a device of a kind is on, as they do for a powered appliance
  ([spec](docs/specs/designation-kinds.md)).
- **Scheduled events.** An on/off control can be turned on or off at a time of day, or at
  sunrise or sunset plus an offset, on chosen days, beside or instead of its rules. A hand
  switch stands until the next event. Sunrise and sunset need the site's latitude and
  longitude, set in Site settings once the name, time zone and location are managed in Sensable
  ([spec](docs/specs/scheduled-events.md)). Add rules opens the form with no rule or event in
  it, so a schedule needs no rule removed first.
- **An alert when a device does not follow its automation.** When an automation has been trying
  to turn a control on or off for longer than a set time, 10 minutes by default, an alert fires
  at the next retry, naming the control, and it resolves once the device follows or nothing is
  asked of it. It is on by default, set on the Alerts settings page and per device
  ([spec](docs/specs/automation-not-followed.md), #317).

### Changed

- **The database password and Pomerium's secrets reach their containers as files**, so
  `docker inspect` and `docker compose config` no longer show them. To upgrade, run
  `./sensable build` and then `./sensable setup` before `./sensable standup`, and
  `./sensable up` after `retire`
  ([spec](docs/specs/secrets-as-files.md), #296).
- **Automation sends keep trying.** A control that does not take a value an automation sent is
  sent it again after waits of 1, 2, 4, 8 and 16 minutes between tries and then every 30 minutes,
  rather than at each of its reports, and its rules say since when it has not followed (#193).
- **`SENSABLE_AUTH_VERIFIER=jwt-header` needs `SENSABLE_AUTH_JWT_HEADER`** set to your proxy's own
  header, such as `Cf-Access-Jwt-Assertion`: Pomerium removes `X-Pomerium-Jwt-Assertion`. To
  upgrade, set it in `.env`, run `./sensable setup` and then `./sensable up`, and point your proxy
  at Pomerium. Under jwt-header, Pomerium refuses `/metrics`, which the app does not guard
  ([spec](docs/specs/jwt-header-pomerium.md), #270).

### Fixed

- **Screen readers announce more save messages.** Site settings, Units and retention, Settings,
  Pair devices and a device's Control section now keep their status line in the page, empty, so
  a message such as "Defaults saved." is read out when it appears (WCAG 2.2, 4.1.3; #347).
- **An open page after a cutover.** A page left open across a blue/green cutover to a new build
  reloads itself onto that build once its live updates reconnect. Before, it could run the old
  build against the new API for up to a day. A page loaded with a hard reload, or frozen in the
  background, catches up later (#232, [spec](docs/specs/client-follows-cutover.md)).
- **Pomerium's config after setup.** `./sensable setup` brings the `pomerium-render` service onto
  the image it ran. Before, the renderer kept the image it was created with and wrote its own
  config back within 2 s, so a release's change to Pomerium's config waited for the next `up`
  (#340, [spec](docs/specs/renderer-follows-setup.md)).
- **jwt-header and Pomerium.** Under `SENSABLE_AUTH_VERIFIER=jwt-header`, setup now gives Pomerium
  a config with every route public but `/metrics`, rather than none, which stopped Pomerium on a
  fresh install and left an earlier sign-in config serving after a switch (#270).
- **Device page, Properties table.** The Actions column's header is for screen readers only, so
  its text no longer shows or widens the column (#311).
- **Automation rules.** A new rule, or a newly picked sensor, starts on the sensor's main reading,
  Temperature on a thermometer, rather than its first numeric property, which was often Battery.
  A rule's sentence leaves out only that main reading, so a rule on Battery now says so.
- **Charts further back than the readings period.** A chart or readings window of two days or
  less whose readings were pruned draws their hourly averages rather than nothing (#171,
  [spec](docs/specs/pruned-raw-window.md)).

## [0.1.0] - 2026-12-14

The first release: a self-hosted dashboard, alerting and phone app for your sensors.

### Added

- **Devices.** Radios are plug-ins, called transports
  ([ADR-0029](docs/adr/0029-radios-as-transport-plug-ins.md)); Zigbee, through Zigbee2MQTT, is
  the one this release ships. Every device it reports is discovered with its properties. Admins
  set up, rename, label, locate and re-interview devices from the UI; with **Pairing** on, they
  pair and remove them, and with **Firmware updates** on, update their firmware. With device
  control on, operators and admins switch devices and change the settings stored on them.
  Dew point and absolute humidity are calculated for every temperature and humidity sensor.
- **Dashboard.** A home page of locations, each with its devices' cards and chart panels, a
  Devices page, and a page per device with charts from 6 hours to a year. Admins choose what a
  device's card shows and a chart line's color; each user sets their own theme, clock, muted
  alerts and time range on **Settings**.
- **Alerts and push.** Thresholds on any reading, plus offline, stale and low-battery alerts
  (and firmware-available, off by default), with hold times, hysteresis, re-notify
  limits and per-device settings. Operators and admins can acknowledge an alert for everyone.
  Notifications reach the installed phone app (PWA) by Web Push.
- **Automations.** While device control is on, rules that admins write on a plug's page switch
  it from sensor readings, with a winner when rules disagree, a fallback when a sensor goes
  quiet, and a pause after it is switched by hand
  ([ADR-0027](docs/adr/0027-rules-act-while-true-with-a-winner-a-fallback-and-a-pause.md)); a
  location's page lists the rules acting there.
- **Sign-in and exposure.** Pomerium signs people in through Google, GitHub, Microsoft or any
  OpenID Connect provider, against an email allowlist of viewers, operators and admins; admins
  manage viewers and operators in the UI. Reach it by port forwarding with automatic HTTPS, a
  Cloudflare Tunnel or your own reverse proxy; or run lan-only, with no sign-in, on a loopback
  or private address, as the demo does.
- **Operations.** `./sensable` sets up, checks, starts, stops, backs up and restores the stack,
  and upgrades the app blue/green (`standup`, `cutover`, `retire`) with a rollback by cutting
  back. SQLite by default, or PostgreSQL with TimescaleDB. A simulator publishes three devices'
  traffic for a demo before the hardware arrives. An image built with `./sensable build` names
  the commit it was built from in its `org.opencontainers.image.revision` label.
- **Security baseline.** Containers run as non-root with a read-only root file system and no
  capabilities where the image allows, and each has a memory limit; a strict Content Security
  Policy; MQTT is never published, and the broker gives each client its own account and topics.
  Python dependencies are locked with hashes and every image is pinned by digest. The image
  carries its license notices.

### Upgrading from a checkout of `main` before this release

Migration 0018 rewrites every stored device ID into a form older versions cannot read, so
crossing it is forward-only:

1. While still on the older version, stop the stack (`./sensable down`) and run
   `./sensable backup`: an older version's backup copies the database files without pausing the
   database.
2. In `config/sensable.yaml`, write each bare IEEE address that names a device whose friendly
   name is something else as `zigbee:<address>`. An address that is still the device's friendly
   name keeps working; the start-up log lists any missed.
3. Upgrade with `./sensable build` then `./sensable up`. The first start takes longer on a large
   install, and on TimescaleDB needs free disk for the decompressed chunks while it runs.
4. To go back, restore the backup from step 1 with the older version.

Blue/green never crosses it: every image that can run as a color already includes it. An
install from when Sensable was called zbui upgrades by the steps in
[the changelog before this release](https://github.com/sjlxndr/sensable/blob/477217e/CHANGELOG.md).

[Unreleased]: https://github.com/sjlxndr/sensable/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/sjlxndr/sensable/releases/tag/v0.5.0
[0.4.0]: https://github.com/sjlxndr/sensable/releases/tag/v0.4.0
[0.3.0]: https://github.com/sjlxndr/sensable/releases/tag/v0.3.0
[0.2.0]: https://github.com/sjlxndr/sensable/releases/tag/v0.2.0
[0.1.0]: https://github.com/sjlxndr/sensable/releases/tag/v0.1.0
