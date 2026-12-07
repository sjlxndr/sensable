# zbui

A self-hosted dashboard, alerting and phone app for **Zigbee sensors**, built on
[Zigbee2MQTT](https://www.zigbee2mqtt.io/). No Home Assistant required.

- **Any Zigbee2MQTT device.** Devices are discovered automatically. Temperature and humidity
  sensors get charts and alerts out of the box; plugs, valves and other sensors show whatever
  they report, with no code changes.
- **Alerts that don't nag.** Thresholds on any reading, plus offline, stale and low-battery
  alerts. Each has a hold time, hysteresis and re-notify limits, can be set differently or
  turned off for one device, and someone handling one can acknowledge it to stop its reminders
  for everyone and take it off the home page. A device waiting for a location raises none.
- **Installable phone app (PWA)** with push notifications. Works on Android, and on iPhone/iPad
  once added to the Home Screen (iOS 16.4+).
- **Safe to put on the Internet.** Sign-in through Google, GitHub, Microsoft or any OpenID Connect
  provider, an email allowlist, automatic HTTPS, and nothing reaches the app without a verified
  identity.
- **One command** to set up, start, back up and restore.

> The first deployment monitors a pop-up greenhouse, so the examples use names like
> `greenhouse_th`. They're just examples: name your devices and locations whatever you like in
> `config/zbui.yaml`.

```
 Zigbee devices ─► USB coordinator ─► Zigbee2MQTT ─► Mosquitto ─► zbui app ─► Pomerium ─► your phone
                                       (pairing)      (MQTT)      (history,   (login +
                                                                   alerts)     HTTPS)
```

## Requirements

- A Linux host (x86-64 or Raspberry Pi 4/5, 64-bit) with **Docker Engine + Compose v2.24** or
  later.
- A Zigbee coordinator supported by Zigbee2MQTT (see [Hardware](#hardware)).
- To reach it from outside your home: a domain name, plus one of: the ability to forward ports
  80/443, a free Cloudflare account, or a reverse proxy container already serving 80/443 on the
  host. See [docs/exposure.md](docs/exposure.md).
- A Google, GitHub or Microsoft account (or your own OIDC provider) for sign-in.

## Quick start

```bash
git clone <this repo> zbui && cd zbui
cp .env.example .env                       # deployment settings
cp config/zbui.example.yaml config/zbui.yaml   # your users; locations and alert rules to start
$EDITOR .env config/zbui.yaml
./zbui up                                   # validates config, generates secrets, starts everything
```

`./zbui up` refuses to start with a clear message if something is missing (no allowed users, no
IdP client ID, an invalid channel, …).

**Try it before the hardware arrives:** keep `COMPOSE_PROFILES=dev` in `.env`. A simulator then
publishes realistic Zigbee2MQTT traffic for three devices, and you can inject problems:

```bash
./zbui sim set greenhouse_th temperature 2    # force a reading
./zbui sim offline greenhouse_plug            # device goes offline
./zbui sim switch greenhouse_plug             # someone presses the plug's button
./zbui sim clear greenhouse_th                # back to normal
```

**When the hardware arrives:** follow [docs/hardware-day.md](docs/hardware-day.md).

## Everyday commands

| Command | What it does |
|---|---|
| `./zbui up` / `down` | start / stop |
| `./zbui status` | services and health |
| `./zbui logs [service]` | follow logs (`app`, `zigbee2mqtt`, `pomerium`, `mosquitto`) |
| `./zbui pair [seconds]` | let new Zigbee devices join (default 120 s) |
| `./zbui backup` / `restore <file>` | everything needed to rebuild, including the Zigbee network key |
| `./zbui check` | validate config without changing anything |
| `./zbui build` | rebuild the images; run it after `git pull`, then `./zbui up` (setup runs inside the app image, so an old image rejects settings it doesn't know) |

## Configuration

| File | What goes there | In git? |
|---|---|---|
| `.env` | domain, TLS mode, sign-in provider, coordinator port and type, Zigbee channel | **no** |
| `config/zbui.yaml` | **admins**, the app's own name, and other users, the site name and time zone, temperature unit, retention, locations, device settings and labels, and alert rules until an admin moves each into zbui | **no** |
| `secrets/` | generated passwords and keys | **no** |
| `data/` | databases, Zigbee network state, certificates | **no** |

Both examples are fully commented. Roles: **viewer** (read-only), **operator** (may switch devices
and change the settings stored on them when device control is on), **admin** (also renames devices, sees raw messages and the optional Z2M
route, and pairs and removes devices when pairing is on). Device control and pairing come from
`features` in `config/zbui.yaml`, and metrics from `ZBUI_METRICS_ENABLED`, until an admin moves them
into zbui under **Admin → Features**; from then on admins turn each on and off there
([spec](docs/specs/features-switch.md)). **Admin → Site** sets the site's name and time zone
([spec](docs/specs/site-area.md)) and its temperature unit and how long raw messages and readings
are kept ([spec](docs/specs/units-retention.md)), each once an admin moves it there from the file.
It also sets the defaults for each user's notification and display preferences, which a user's own
choice overrides, and the installed app's description and theme color
([spec](docs/specs/site-settings.md)). **Admin → Users** moves viewers and operators into zbui;
from then on admins add and remove them there, and admins stay in `config/zbui.yaml`
([spec](docs/specs/users-in-zbui.md)). `app_name` in `config/zbui.yaml` renames the app where the
UI says "zbui"; zbui keeps the last name set, so removing the line changes nothing
([spec](docs/specs/app-name.md)).

After changing `.env`, the admins or `app_name` in `config/zbui.yaml`, or an area of the file not
yet moved into zbui, run `./zbui up`; an area moved into zbui is changed there, and editing the file
no longer changes it. `./zbui up` re-runs setup, and the running stack picks up the change: Pomerium
reloads its routes, policies, IdP settings and certificate in place, and Compose recreates the app
or Mosquitto when a file it reads only at start has changed. With nothing changed, it leaves every
container running. After changing `ZBUI_TLS`, also run `./zbui restart pomerium`: an in-place switch
to or from `acme` is untested ([#69](https://github.com/sjlxndr/zbui/issues/69)).

## Hardware

Any [Zigbee2MQTT-supported coordinator](https://www.zigbee2mqtt.io/guide/adapters/) works. Set
`ZBUI_ZIGBEE_ADAPTER` accordingly:

| Coordinator | Adapter | Notes |
|---|---|---|
| SONOFF ZBDongle-E (EFR32MG21) | `ember` | needs EmberZNet 7.4+ firmware; see hardware-day step 2 |
| SONOFF ZBDongle-P (CC2652P) | `zstack` | |
| ConBee II/III, RaspBee | `deconz` | |
| SMLIGHT SLZB-06 (network) | `zstack` or `ember` | `ZBUI_ZIGBEE_SERIAL_PORT=tcp://<ip>:6638` |

Use a **USB extension cable** and keep the stick away from USB 3 ports. If the host runs
ModemManager, tell it to leave the stick alone ([hardware-day](docs/hardware-day.md) step 1,
item 5), or it can probe the stick with modem commands on every boot.

Reference devices: SONOFF SNZB-02WD (temperature/humidity) and THIRDREALITY smart plug
(3RSP02028BZ). Any other device works too; anything that isn't temperature or humidity is shown
as reported values.

## Security model (short version)

- Only Pomerium listens on the network. It handles HTTPS and sign-in and only forwards requests
  from allowlisted users.
- Each request carries a signed identity token. The app verifies it (signature, issuer, audience,
  expiry) **and** re-checks the allowlist, so a proxy misconfiguration fails closed.
- MQTT is internal only, with a separate account and topic permissions for each service.
- Containers run as your user, read-only, with all Linux capabilities dropped.
- Secrets are generated locally and never committed.

Details: [docs/architecture.md](docs/architecture.md), [SECURITY.md](SECURITY.md).

## Troubleshooting

| Symptom | Fix |
|---|---|
| Browser warns about the certificate (local mode) | Trust `data/certs/ca.crt`: [docs/local-tls.md](docs/local-tls.md) |
| "Your account is not on this site's allowlist" | An admin adds the exact email from your IdP under **Admin → Users**; an admin, or a site that has not moved users into zbui, goes in `auth.users`, applied as [Configuration](#configuration) says |
| Signed in, but the page says "session expired" | Tap **Sign in**. Sessions last `ZBUI_SESSION_LIFETIME` (30 days by default) |
| No push notifications on iPhone | Add to Home Screen first, open from there, then enable in Settings |
| Zigbee2MQTT can't open the serial port | [docs/hardware-day.md](docs/hardware-day.md#4-start-zigbee2mqtt-and-confirm-it-talks-to-the-coordinator) |
| Devices show "Offline" | Check `./zbui logs zigbee2mqtt`; battery devices only report every few minutes to an hour |

## Documentation

- [Architecture](docs/architecture.md) and [decision records](docs/adr/)
- [Hardware day runbook](docs/hardware-day.md)
- [Sign-in providers](docs/idp/README.md) · [Exposure options](docs/exposure.md) · [Local HTTPS](docs/local-tls.md)
- API: OpenAPI 3.1 at `/api/v1/openapi.json`, also in
  [docs/api/openapi.json](docs/api/openapi.json). Interactive docs (Swagger UI) at
  `/api/v1/docs` are for development only and need `ZBUI_API_DOCS_ENABLED=true`
  ([CONTRIBUTING](CONTRIBUTING.md))

## License

[Apache-2.0](LICENSE). Zigbee2MQTT (GPL-3.0) runs as a separate container and talks to zbui only
over MQTT.
