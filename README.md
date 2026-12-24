# Sensable

A self-hosted dashboard, alerting and phone app for your sensors. No Home Assistant required.

- **Any Zigbee2MQTT device, discovered automatically.** Temperature and humidity
  sensors get charts and alerts out of the box; plugs, valves and other sensors show whatever
  they report, with no code changes.
- **Alerts that don't nag.** Thresholds on any reading, plus offline, stale and low-battery
  alerts. Each has a hold time, hysteresis and re-notify limits, can be set differently or
  turned off for one device, and someone handling one can acknowledge it to stop its reminders
  for everyone and take it off the home page. A device waiting for a location raises none.
- **Installable phone app (PWA)** with push notifications. Works on Android, and on iPhone/iPad
  once added to the Home Screen (iOS 16.4+).
- **Safe to put on the Internet.** Sign-in through Google, GitHub, Microsoft or any OpenID Connect
  provider, an email allowlist and automatic HTTPS. Only signed-in people on the allowlist see
  your devices and readings. The site's name, description and theme color are public, so phones
  can install the app. lan-only, the demo below, has no sign-in: setup allows it only on a
  loopback or private address, where whoever can reach it is the admin.
- **One command** to set up, start, back up and restore.

Radios are plug-ins, called transports. Two are available today: Zigbee, through
[Zigbee2MQTT](https://www.zigbee2mqtt.io/), and generic JSON over MQTT, for ESPHome, Tasmota and
homemade gateways ([docs/transports/generic.md](docs/transports/generic.md)). ChirpStack and The
Things Network are planned. [docs/specs/transports.md](docs/specs/transports.md) says how a
transport is added.

<p>
  <img src="docs/images/home-desktop.png" width="640" alt="The home page in a desktop browser: a chart of the greenhouse and outdoor temperatures over the last 24 hours, the greenhouse warming well above outdoors in the afternoon, and a card with the porch sensor's temperature and humidity.">
  <img src="docs/images/location-phone.png" width="195" alt="The Greenhouse location on a phone: the same 24-hour temperature chart above the greenhouse outlet's card, showing it on and drawing 45 W.">
</p>

*The [Try it first](#quick-start) demo with the simulator's three sample devices. For these
pictures, a day of history was generated from the simulator's weather model; a fresh demo's chart
starts empty and fills as readings arrive.*

> The first deployment monitors a pop-up greenhouse, so the examples use names like
> `greenhouse_th`. They're just examples: name your devices and locations whatever you like in
> `config/sensable.yaml`.

```
 Zigbee devices ─► USB coordinator ─► Zigbee2MQTT ─► Mosquitto ─► Sensable app ─► Pomerium ─► your phone
                                       (pairing)      (MQTT)      (history,   (login +
                                                                   alerts)     HTTPS)
```

## Requirements

- A Linux host (x86-64) with **Docker Engine 23** or later and **Compose v2.24** or later. The
  app image is built on your machine with BuildKit, which Docker Engine uses by default from
  version 23, unless you use a release's [prebuilt image](#prebuilt-images). A 64-bit Raspberry
  Pi 4 or 5 should work but is untested ([#294](https://github.com/sjlxndr/sensable/issues/294)).
- A Zigbee coordinator supported by Zigbee2MQTT (see [Hardware](#hardware)).
- To reach it from outside your home: a domain name, plus one of: the ability to forward ports
  80/443, a free Cloudflare account, or a reverse proxy container already serving 80/443 on the
  host. See [docs/exposure.md](docs/exposure.md).
- A Google, GitHub or Microsoft account (or your own OIDC provider) for sign-in. The demo below
  needs none.

## Quick start

```bash
git clone https://github.com/sjlxndr/sensable.git sensable && cd sensable
cp .env.example .env                       # deployment settings
cp config/sensable.example.yaml config/sensable.yaml   # your users; locations and alert rules to start
$EDITOR .env config/sensable.yaml
./sensable up                                   # validates config, generates secrets, starts everything
```

`./sensable up` refuses to start with a clear message if something is missing (no allowed users, no
IdP client ID, an invalid channel, …).

The first `./sensable up` also builds the app image from this checkout: it downloads the base
images, builds the web app, updates the OS packages and installs the Python ones, so the first
start takes longer than later ones, most of all on a slower host. Releases after v0.1.0 also
publish a prebuilt image, for amd64 and arm64, which an install can pull instead: see
[Prebuilt images](#prebuilt-images).

**Try it first, on this machine, with no sign-in provider:** in a fresh clone, run

```bash
cp .env.example .env
cp config/sensable.example.yaml config/sensable.yaml
cat >> .env <<'EOF'
SENSABLE_AUTH_VERIFIER=lan-only
SENSABLE_HTTPS_BIND=127.0.0.1
SENSABLE_HTTP_BIND=127.0.0.1
EOF
./sensable up
```

and open <https://sensable.localhost>, after trusting `data/certs/ca.crt` as
[docs/local-tls.md](docs/local-tls.md) says (or accepting the browser's warning). lan-only has no
sign-in: whoever can reach the address it is published on is the admin, so here that is this
machine's loopback address, and setup refuses a public one. It needs Docker Engine 28.3.3 or
later, which keeps a loopback port off the rest of your network ([docs/exposure.md](docs/exposure.md)).
To go live, remove the three appended lines and set up sign-in as above.

**Before the hardware arrives:** keep `COMPOSE_PROFILES=dev` in `.env`. A simulator then
publishes realistic Zigbee2MQTT traffic for three devices, and three generic devices too once
`SENSABLE_TRANSPORTS` lists `generic`; you can inject problems into the Zigbee ones:

```bash
./sensable sim set greenhouse_th temperature 2    # force a reading
./sensable sim offline greenhouse_plug            # device goes offline
./sensable sim switch greenhouse_plug             # someone presses the plug's button
./sensable sim clear greenhouse_th                # back to normal
```

**When the hardware arrives:** follow [docs/hardware-day.md](docs/hardware-day.md).

## Everyday commands

| Command | What it does |
|---|---|
| `./sensable up` / `down` | start / stop |
| `./sensable status` | services and health |
| `./sensable logs [service]` | follow logs (`app-blue`/`app-green`, `zigbee2mqtt`, `pomerium`, `mosquitto`) |
| `./sensable pair [seconds]` | let new Zigbee devices join (default 120 s) |
| `./sensable backup` / `restore <file>` | everything needed to rebuild, including the Zigbee network key |
| `./sensable check` | run every check setup runs, without changing anything |
| `./sensable build` | rebuild the images; run it after `git pull`, then `./sensable up` (setup runs inside the app image, so an old image rejects settings it doesn't know) |
| `./sensable standup [color]` | build the new version (or pull it, with a [prebuilt image](#prebuilt-images)) and bring the idle color up beside the active one (parked), ready to cut over |
| `./sensable cutover [color]` | switch the active color: demote the old one, promote the target, move the ingress |
| `./sensable retire [color]` | stop and remove the now-idle color after a cutover |

`build`, then `up`, upgrades in place. For an upgrade with a way back, `standup` starts the new
version beside the running one (the app runs as two colors, `app-blue` and `app-green`),
`cutover` switches to it, and a `cutover` back returns to the old one until `retire` removes it
([ADR-0032](docs/adr/0032-blue-green-app-behind-a-controlled-ingress.md)). No switch changes
Pomerium's config: a release's change to it takes effect when `setup` runs, which `up` does, so on
the `standup` path run `./sensable setup` after `standup`. When the new version will migrate the
database, or `cutover` cannot tell, it first runs `./sensable backup` (`SENSABLE_CUTOVER_BACKUP=0`
skips it). If the migration turns out wrong later, `restore` that archive and `up` to go back. Both
colors share one image tag, and `standup` rebuilt it, but first tagged the image the old
color ran as `sensable:local-previous` (`<image>-previous` under another `SENSABLE_IMAGE` or
`SENSABLE_VERSION`): run `docker tag sensable:local-previous sensable:local` before that `up`. The
next `standup` moves that tag; once it has, or where none exists, check out the release the old
color ran and `./sensable build` instead.

### Prebuilt images

Each release after v0.1.0 publishes the app image as `ghcr.io/sjlxndr/sensable:<version>`, for
amd64 and arm64, built from the release's tag by
[`.github/workflows/release.yml`](.github/workflows/release.yml). To run it rather than build,
check out the release's tag (`git checkout v<version>`), add this line to `.env`, and
`./sensable up`:

```bash
SENSABLE_IMAGE=ghcr.io/sjlxndr/sensable
```

The version is the release tag the checkout is at, never a setting: `./sensable` runs
`ghcr.io/sjlxndr/sensable:<that tag without its v>`, and stops when the checkout is not at a release
tag. When a release and its pre-releases tag the same commit, the release wins, else the highest
pre-release. `.env` must not set `SENSABLE_VERSION`; `docker compose` run by hand needs it in its
shell. With `SENSABLE_IMAGE` naming a registry, `setup` (which `up` runs) pulls the image when it is missing, and `standup`
pulls the color's image, where both would otherwise build. To upgrade, check out the new release's
tag, then `standup`, `setup`, `cutover` and `retire` as above, or `up` in place. `compose.yaml` and
`./sensable` come from the checkout, the same tag as the image. `./sensable build` still
builds from the checkout, and replaces the pulled image under the same tag. Until `retire`, a
`cutover` back returns to the old release; check out the old release's tag before any `up`. After
`retire`, check out the old release's tag and `up`: its image is still on the host. If `cutover`
took a backup (see above), `restore` it first. Releases up to 0.4.0 read the version from
`SENSABLE_VERSION`, so on one of those put `SENSABLE_VERSION=<that version>` before each
`./sensable` command. To check that this repository's workflow built an image:
`gh attestation verify oci://ghcr.io/sjlxndr/sensable:0.2.0 --repo sjlxndr/sensable`.

## Configuration

| File | What goes there | In git? |
|---|---|---|
| `.env` | domain, TLS mode, sign-in provider, coordinator port and type, Zigbee channel | **no** |
| `config/sensable.yaml` | **admins**, the app's own name, and other users, the site name, time zone and location, temperature unit, retention, locations, device settings and labels, and alert rules until an admin moves each into Sensable | **no** |
| `secrets/` | generated passwords and keys | **no** |
| `data/` | databases, Zigbee network state, certificates | **no** |

Both examples are fully commented. Roles: **viewer** (read-only), **operator** (may switch devices
and change the settings stored on them when device control is on), **admin** (also renames devices,
sees raw messages and the optional Z2M route, and pairs and removes devices when pairing is on).
Device control, pairing and firmware updates come from `features` in `config/sensable.yaml`, and
metrics from `SENSABLE_METRICS_ENABLED`, until an admin moves them into Sensable under **Admin →
Features**; from then on admins turn each on and off there ([spec](docs/specs/features-switch.md)). **Admin → Site**
sets the site's name, time zone and location ([spec](docs/specs/site-area.md)) and its
temperature unit and how long raw messages and readings are kept ([spec](docs/specs/units-retention.md)), each once an
admin moves it there from the file. It also sets the defaults for each user's notification and
display preferences, which a user's own choice overrides, and the installed app's description and
theme color ([spec](docs/specs/site-settings.md)) and its icon, drawn from one image an admin
picks ([spec](docs/specs/app-icons.md)). **Admin → Users** moves viewers and operators
into Sensable; from then on admins add and remove them there, and admins stay in
`config/sensable.yaml` ([spec](docs/specs/users-in-zbui.md)). `app_name` in `config/sensable.yaml`
renames the app where the UI says "Sensable"; Sensable keeps the last name set, so removing the line
changes nothing ([spec](docs/specs/app-name.md)).

After changing `.env`, the admins or `app_name` in `config/sensable.yaml`, or an area of the file
not yet moved into Sensable, run `./sensable up`; an area moved into Sensable is changed there, and
editing the file no longer changes it. `./sensable up` re-runs setup, and the running stack picks up
the change: Pomerium reloads its routes, policies, IdP settings and certificate in place, and
Compose recreates the app or Mosquitto when a file it reads only at start has changed. With nothing
changed, it leaves every container running. After changing `SENSABLE_TLS`, also run `./sensable
restart pomerium`: a switch to or from `acme` in place is not tested, because a test would need its
own ACME server ([#69](https://github.com/sjlxndr/sensable/issues/69)).

## Hardware

Any [Zigbee2MQTT-supported coordinator](https://www.zigbee2mqtt.io/guide/adapters/) works. Set
`SENSABLE_ZIGBEE2MQTT_ADAPTER` accordingly:

| Coordinator | Adapter | Notes |
|---|---|---|
| SONOFF ZBDongle-E (EFR32MG21) | `ember` | needs EmberZNet 7.4+ firmware; see hardware-day step 2 |
| SONOFF ZBDongle-P (CC2652P) | `zstack` | |
| ConBee II/III, RaspBee | `deconz` | |
| SMLIGHT SLZB-06 (network) | `zstack` or `ember` | `SENSABLE_ZIGBEE2MQTT_SERIAL_PORT=tcp://<ip>:6638` |

Use a **USB extension cable** and keep the stick away from USB 3 ports. If the host runs
ModemManager, tell it to leave the stick alone ([hardware-day](docs/hardware-day.md) step 1,
item 5), or it can probe the stick with modem commands on every boot.

Reference devices: SONOFF SNZB-02WD (temperature/humidity) and THIRDREALITY smart plug
(3RSP02028BZ). Any other device works too; anything that isn't temperature or humidity is shown
as reported values.

## Security model (short version)

- Pomerium is the only part of Sensable that takes connections from outside the host. With
  `SENSABLE_TLS=local` or `acme` it publishes ports 80 and 443 and handles HTTPS. With `tunnel`,
  `cloudflared` dials out to Cloudflare, and [docs/exposure.md](docs/exposure.md) has you bind
  those ports to loopback; with `proxy`, Pomerium publishes no port and your own
  reverse proxy reaches it over a shared Docker network. In both, HTTPS ends in front of
  Pomerium. The Zigbee2MQTT frontend listens on this host's loopback address unless
  `SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND` puts it on a LAN address.
- Pomerium signs an identity token onto each request it forwards. The app checks it on every
  route that serves data (signature, audience, expiry, and the issuer where one is set) **and**
  re-checks the allowlist, so a proxy misconfiguration fails closed for your data. The rest, such
  as the web app's own files, the API's description and `/metrics`, relies on Pomerium's check
  alone. lan-only sends no token: the app treats a request from the private networks it is set
  up for as the admin's, and refuses any other.
- MQTT stays on the stack's internal network, with a separate account and topic permissions for
  each service, unless you load `compose.generic-lan.yaml` for generic devices on your network.
  That overlay publishes the broker's plain MQTT port on the address you choose; anonymous login
  stays refused and every account stays held to its topics, but passwords cross your network
  unencrypted ([docs/transports/generic.md](docs/transports/generic.md)).
- Containers run as your user, read-only, with all Linux capabilities dropped, except the
  optional TimescaleDB database, which runs with a writable filesystem and Docker's default
  capabilities.
- Secrets are generated locally and never committed.

Details: [docs/architecture.md](docs/architecture.md), [SECURITY.md](SECURITY.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Browser warns about the certificate (local mode) | Trust `data/certs/ca.crt`: [docs/local-tls.md](docs/local-tls.md) |
| "Your account is not on this site's allowlist" | An admin adds the exact email from your IdP under **Admin → Users**; an admin, or a site that has not moved users into Sensable, goes in `auth.users`, applied as [Configuration](#configuration) says |
| Signed in, but the page says "session expired" | Tap **Sign in**. Sessions last `SENSABLE_SESSION_LIFETIME` (30 days by default) |
| No push notifications on iPhone | Add to Home Screen first, open from there, then enable in Settings |
| Zigbee2MQTT can't open the serial port | [docs/hardware-day.md](docs/hardware-day.md#4-start-zigbee2mqtt-and-confirm-it-talks-to-the-coordinator) |
| Devices show "Offline" | Check `./sensable logs zigbee2mqtt`; battery devices only report every few minutes to an hour |

## Documentation

- [Where to start, and what the rest of `docs/` is](docs/README.md)
- [Architecture](docs/architecture.md) and [decision records](docs/adr/)
- [Hardware day runbook](docs/hardware-day.md)
- [Sign-in providers](docs/idp/README.md) · [Exposure options](docs/exposure.md) · [Local
  HTTPS](docs/local-tls.md)
- API: OpenAPI 3.1 at `/api/v1/openapi.json`, also in
  [docs/api/openapi.json](docs/api/openapi.json). Interactive docs (Swagger UI) at
  `/api/v1/docs` are for development only and need `SENSABLE_API_DOCS_ENABLED=true`
  ([CONTRIBUTING](CONTRIBUTING.md))

## License

[Apache-2.0](LICENSE). Zigbee2MQTT (GPL-3.0) runs as a separate container and talks to Sensable only
over MQTT.
