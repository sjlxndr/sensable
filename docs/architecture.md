# Architecture

Status: **accepted 2026-11-26; implemented in 0.1.0.** Each decision is recorded as an ADR in
`docs/adr/` (MADR).

## 1. What this is

A self-hosted, general-purpose **monitoring and control app for sensors and switches**: it
ingests any device its transports report, stores readings, evaluates alert rules, and serves an
authenticated, installable (PWA) web UI with Web Push. Radios are transport plug-ins
([ADR-0029](adr/0029-radios-as-transport-plug-ins.md), [spec](specs/transports.md)): Zigbee2MQTT
and generic JSON over MQTT ([docs/transports/generic.md](transports/generic.md)) are built so far.

It is **not a greenhouse app.** The greenhouse is the first deployment and the worked
example in the docs. Nothing domain-specific lives in code:

| Concept | Generic model | Greenhouse example (config only) |
|---|---|---|
| Device | Any device a transport reports; with Zigbee2MQTT, discovered from `zigbee2mqtt/bridge/devices` | `greenhouse_th`, `outdoor_th`, `greenhouse_plug` |
| Location / group | User-defined, hierarchical labels | "Greenhouse", "Porch (ambient)" |
| Property | Any property a transport describes; with Zigbee2MQTT, any `exposes` entry (numeric, binary, enum, …) | `temperature`, `humidity`, `state`, `power` |
| Alert rule | Generic: threshold + hysteresis on any numeric property; stale/offline; low battery | Greenhouse < 4 °C |
| Dashboard | Rendered from locations + device capabilities; a location's panels in place of its cards, and panels with no location at the top | Greenhouse vs outdoor chart |

Name: **Sensable** ([ADR-0028](adr/0028-rename-to-sensable.md), superseding
[ADR-0013](adr/0013-project-name-zbui.md)).

## 2. Components

```mermaid
flowchart LR
  subgraph Internet
    U[Phone / browser<br/>installed PWA]
    IdP[Third-party IdP<br/>Google / GitHub / Microsoft]
    PS[Browser push service<br/>FCM / APNs / Mozilla]
  end

  subgraph Host["Docker host (only the proxy publishes ports, plus the Z2M frontend on loopback or LAN)"]
    P[Identity-aware proxy<br/>Pomerium · TLS · authn/authz]
    A[Sensable app<br/>API · UI · ingest · alerts · push]
    DB[(SQLite<br/>./data)]
    M[Mosquitto<br/>authn + per-client ACL]
    Z[Zigbee2MQTT<br/>./z2m state]
    S[Simulator<br/>profile: dev]
  end

  C[[Coordinator USB<br/>e.g. ZBDongle-E]] -- serial --> Z
  Z -- "zigbee2mqtt/#" --> M
  S -. "same topics, dev only" .-> M
  M -- subscribe --> A
  A -- "…/set (operator role only),<br/>bridge/request/permit_join, device/remove, device/rename,<br/>device/interview, device/configure<br/>and device/ota_update/check and update (admin only)" --> M
  A --- DB
  U -- HTTPS 443 --> P
  P -- "OIDC" --> IdP
  P -- "HTTP + signed JWT" --> A
  P -- "admin users only, or LAN-only" --> Z
  A -- "RFC 8030/8291/8292" --> PS --> U
```

Docker networks: `mqtt` (mosquitto, z2m, app, simulator — internal, no egress needed except
z2m OTA if enabled) and `edge` (proxy, app, z2m frontend). MQTT is published only with the
`compose.generic-lan.yaml` overlay, for generic devices on the owner's network: it publishes
Mosquitto's plain listener on `SENSABLE_GENERIC_MQTT_BIND` and attaches Mosquitto alone to a third
network, `mqtt-lan`, since Docker publishes no port from a container on internal networks only
([ADR-0036](adr/0036-mqtt-on-the-network-for-generic-gateways.md)).

## 3. Data flow

1. **Ingest.** Each transport named in `SENSABLE_TRANSPORTS` has its own MQTT connection
   (`app/src/sensable/connections.py`). The transport turns each message into neutral events
   (a device described, the device list, a report, an availability change, its health), which
   `app/src/sensable/ingest.py` applies ([transports.md](specs/transports.md)). The Zigbee2MQTT
   transport (`app/src/sensable/transports/zigbee2mqtt/`) subscribes to `<base_topic>/#` (base
   topic configurable, default `zigbee2mqtt`). Handled topics, exactly as Zigbee2MQTT publishes
   them:
   - `<base>/bridge/devices` (retained) → device catalog: IEEE address, model, vendor,
     power source, and the `exposes` definitions (property name, type, unit, value range, access).
   - `<base>/bridge/state`, `<base>/bridge/info` → coordinator health, channel, version, and
     whether permit join is open and until when.
   - `<base>/bridge/event` → joins, interviews and leaves (step 7).
   - `<base>/<friendly_name>` → state payload (JSON object).
   - `<base>/<friendly_name>/availability` → `{"state":"online"|"offline"}` (requires
     availability enabled in Z2M; enabled in our template).
   - `<base>/bridge/response/<request>` → the answer to a bridge request Sensable sent, matched by
     topic and `transaction` (ADR-0015, ADR-0016). Sensable sends seven: `permit_join`,
     `device/remove`, `device/rename`, `device/interview`, `device/configure`, and
     `device/ota_update/check` and `device/ota_update/update`, which carry only the device's
     address, never a firmware source ([ADR-0031](adr/0031-firmware-updates-as-a-transport-capability.md),
     [spec](specs/firmware-updates.md)).

   The generic transport (`app/src/sensable/transports/generic/`) subscribes to
   `<base>/+/state`, `<base>/+/availability` and `<base>/+/meta` (default base `sensable`), the
   schema in [docs/transports/generic.md](transports/generic.md); its devices appear on their
   first message, and an optional retained `meta` describes them.
2. **Normalize.** For each state message that is a report, not one Z2M only republishes
   ([republished-state spec](specs/republished-state.md)): store the raw JSON once; for each key
   whose `exposes` entry is numeric or binary, write a typed row `(device, property, ts, value)`.
   Unknown keys stay in raw JSON and are still shown in the UI. **This is why new device types
   need no code changes**: the catalog tells us what a key means and its unit.
3. **Identity.** Devices are keyed by a namespaced ID, `zigbee:<IEEE address>`, not by friendly
   name, so a rename in Z2M doesn't orphan history. Friendly name is a mutable attribute
   ([transports.md](specs/transports.md), phase 1).
4. **Evaluate.** Each new value from a report runs through the rule engine (section 6).
5. **Serve.** REST API under `/api/v1`, SSE stream for live updates, static PWA.
6. **Control (later, designed now).** Writable exposes (`access` bit 2) can be set via
   `POST /api/v1/devices/{id}/commands` → `<base>/<name>/set`. Requires the `operator` role.
   Settings stored on a device (Zigbee2MQTT's `config` exposes it both reports and writes) are
   changed through `PUT /api/v1/devices/{id}/remote-settings/{key}` instead, written by the
   device's transport; a change is stored
   and tracked until a report carries it, for up to a day
   ([ADR-0026](adr/0026-remote-settings-behind-a-transport-interface.md),
   [spec](specs/remote-settings.md)).
7. **Pair.** With pairing on (`features.pairing`, or **Admin → Features** once the `features`
   area is managed in Sensable, [spec](specs/features-switch.md)), admins open permit join
   (`/api/v1/transports/zigbee2mqtt/permit-join`) and remove devices through
   `<base>/bridge/request/permit_join` and
   `<base>/bridge/request/device/remove`
   ([ADR-0015](adr/0015-pairing-from-the-zbui-ui.md)). Join progress from `bridge/event` reaches
   every signed-in user over SSE as the `pairing` event, whatever the flag says.

## 4. Configuration model

12-Factor: secrets and deployment values in `.env`; everything else in one commented
`config/sensable.yaml`. Both have committed `*.example` files; real ones are git-ignored.

```yaml
# config/sensable.example.yaml (sketch)
app_name: "Garden Sense"       # the app's own name in the UI, stored at start (specs/app-name.md)
site:                          # until an admin moves them into Sensable (specs/site-area.md)
  name: "My Garden"            # shown in UI title / notifications
  timezone: UTC                # or a zone name; all displayed times; storage and API are UTC
units: { temperature: celsius } # default display unit, until moved into Sensable (specs/units-retention.md)

auth:
  verifier: pomerium           # pomerium | jwt-header | lan-only (ADR-0005)
  idp:                         # passed to Pomerium; any OIDC issuer works
    provider: google           # google | github | azure | okta | auth0 | oidc (Keycloak, Authentik, ...)
    # issuer_url: https://keycloak.example.com/realms/home   # for provider: oidc
  users:                       # allowlist; everyone else is denied at proxy AND app
    - email: alice@example.com
      roles: [admin]           # admin ⊃ operator ⊃ viewer
    - email: bob@example.com
      roles: [viewer]

locations:                     # seeds locations until an admin moves them into Sensable (ADR-0017)
  - id: greenhouse
    name: Greenhouse
  - id: porch
    name: Porch (ambient)

devices:                       # optional overrides; undeclared devices still appear
  greenhouse_th: { location: greenhouse, label: "Greenhouse sensor" }
  outdoor_th:    { location: porch,      label: "Outdoor ambient" }
  greenhouse_plug:
    location: greenhouse
    label: "Heater outlet"
    designation: { kind: powered_appliance, name: Heater, property: power, above: 50 }

panels:                        # views on a location's page and the home page (ADR-0014)
  - kind: chart
    location: greenhouse
    title: Greenhouse temperatures
    settings:
      lines:
        - { device: greenhouse_th, property: temperature }
        - { device: outdoor_th, property: temperature, label: Outdoors }
      shade: [greenhouse_plug]  # shades the Heater's running periods

alerts:
  defaults:
    stale_after: 30m           # nothing new from the device in this long → stale
    battery_low: 20            # %
  rules:
    - name: Greenhouse too cold
      device: greenhouse_th
      property: temperature
      below: 4                 # SI units, always
      hysteresis: 1            # clears only at >= 5
      for: 10m                 # must hold this long before firing
      repeat: 2h               # re-notify interval while active
```

The bootstrap script (`./sensable setup` or `make setup`) generates secrets, writes the Z2M and
Mosquitto configs from these values, renders Pomerium policy from `auth.users` (or, after the
users switch below, from the file's admins and the users Sensable manages), and validates everything
against a JSON Schema, failing fast with a line-numbered error.

Viewers and operators come from `auth.users` until an admin chooses **Admin → Users → Manage
users in Sensable** ([users-in-zbui.md](specs/users-in-zbui.md)). After that one-way switch the
database holds them; the app checks them together with the file's admins, and writes them to
`data/app/users/users.json`. Pomerium's config is rendered by setup and by the `pomerium-render`
service, which has no network and polls every 2 seconds, from that list and the non-secret base
setup writes to `data/pomerium-base/base.json`; the app never writes Pomerium's config
([ADR-0025](adr/0025-pomerium-config-rendered-by-its-own-container.md)).

Locations and each device's `location` come from this file until an admin chooses **Admin →
Locations → Manage locations in Sensable** (ADR-0017). That one-way switch copies them into the
database, which sets them from then on; the file's `locations` ids still say which ids the
file's alert rules may name.

Alert rules, the built-in alerts' settings, the default repeat and the notification cap follow
it too: **Admin → Alerts → Manage alerts in Sensable** copies the `alerts` section into the
database, after which admins add, edit and delete rules and turn each built-in alert on or off
there, with no restart ([spec](specs/alerts-switch.md)).

Each device's `hidden`, `stale_after`, `designation` and `label`, its card's readings, and the
top-level `panels` follow the same pattern with a switch of their own, **Devices → Device settings →
Manage device settings in Sensable** (phase 1 of ADR-0018, [spec](specs/device-settings.md)). After
it, admins set hidden, stale-after, the designation, the card's readings and the label from each
device's page, and edit panels on the Administration page and unhide devices on the Devices page
([spec](specs/admin-page.md), [panels](specs/location-panels.md), [chart
panels](specs/chart-panel.md), [labels](specs/device-labels.md)); the file's values for those keys
are ignored. `location` is unaffected by it.

A panel `kind` and a designation `kind` are add-ons ([spec](specs/kind-add-ons.md)). Each lives
in a folder of its own on both sides: `app/src/sensable/panels/kinds/<kind>/` and
`web/src/panels/kinds/<kind>/` for a panel kind, `app/src/sensable/designations/types/<type>/` and
`web/src/designations/types/<type>/` for a designation type, with the kind's tests beside its
code. Two registries find them: the backend's discovery imports each folder at startup, and the
frontend's `import.meta.glob` bundles each folder at build time. The core validates a panel's
`settings` and a device's `designation` with the installed kind's models and names no kind
itself. A stored panel whose kind is not installed is kept as it was and listed as not
installed; a stored designation whose type is not installed is kept and reads as none.
`.github/kind-removal` checks that the core passes its tests with every kind, type
and transport folder deleted.

A designation type may be **kinded**: offered once per device kind an admin adds on the
Administration page, its designations carrying the kind's id as `device_kind`
([spec](specs/designation-kinds.md)). Kinds are data in the `device_kinds` table, managed only
while device settings are managed in Sensable; the core stores and checks them and names no type.
The `running` type is the kinded one: a device of a kind runs while a stored property reads above
a threshold, the rule it shares with the powered appliance in `designations/running.py`.

## 5. Storage

- `devices` (ID, friendly name, owning transport, model, exposes JSON, last_seen, availability)
- `messages` (device, ts, raw JSON) — retention configurable, default 30 days, set under
  **Admin → Site** once moved into Sensable ([spec](specs/units-retention.md))
- `readings` (device, property, ts, value REAL) — narrow table, indexed `(device, property, ts)`
- `readings_hourly` (min/max/sum/count): completed hours rolled up every 10 minutes, kept
  indefinitely
- Dew point and absolute humidity are stored in `readings` like reported properties, one row
  each per message from a device with temperature and humidity
  ([ADR-0020](adr/0020-derived-properties-computed-at-ingest.md))
- A designated appliance's running periods, shaded on `kind: chart` panels, have no table:
  they are derived per request from `readings` with `LAG()`, so they reach back as far as
  `retention.readings` ([spec](specs/chart-panel.md))
- `alert_state`, `alert_events`, `users`, `push_subscriptions`, `user_prefs`
- `alert_rules` ([spec](specs/alerts-switch.md)) and `device_alerts`, a device's alerts off
  and its own settings of rules and built-in alerts ([spec](specs/alerts-per-device.md)):
  empty until an admin moves alerts into Sensable
- `locations` and `device_locations`: empty until an admin moves locations into Sensable
  ([ADR-0017](adr/0017-manage-locations-from-the-zbui-ui.md))
- `device_settings` (device, hidden, stale_after_seconds, designation JSON, card_properties
  JSON) and `panels` (id, kind, location or null for the home page, position, title, settings
  JSON): empty until an admin moves device settings into Sensable
  ([spec](specs/device-settings.md), [panels](specs/location-panels.md),
  [home page](specs/home-panels.md))
- `property_overrides` (device, property, fields JSON): an admin's per-device, per-property
  override of a property's spec ([spec](specs/transports.md))
- `device_kinds` (ID, name): the device kinds admins add ([spec](specs/designation-kinds.md))

Volume check: a few sensors reporting every 1–5 min ≈ 10k rows/day. SQLite (WAL mode) handles
years of this on a Pi.

Storage is pluggable ([ADR-0004](adr/0004-pluggable-storage-sqlite-postgres-timescale.md)):
`SENSABLE_DATABASE_URL` selects `sqlite` (default) or `postgresql`. On Postgres, if the
`timescaledb` extension is present, `readings` becomes a hypertable and old chunks are compressed.
The hourly rollup job is the same on every backend (see ADR-0004). Alembic migrations are
dialect-aware, and the local suite (`.github/local-suite`) runs the storage tests against
SQLite and TimescaleDB (plain PostgreSQL is not tested; see
[storage-test-reset.md](specs/storage-test-reset.md)).

## 6. Alerting

Per (rule, device) state machine: `ok → pending (condition true, waiting out "for") → firing →
ok (only after crossing the clear threshold)`. That gives hysteresis and debounce. A rule has up
to three levels, info, warning and critical, each on or off with its own value; one alert per
rule and device moves between them, escalating at once and easing back one hysteresis past a
level ([spec](specs/alerts-switch.md)).

- **Rule types:** threshold (any numeric property, `above`/`below` + clear bound), stale (no
  report from the device within `stale_after`; state Z2M only republishes does not count, see
  [the republished-state spec](specs/republished-state.md)), offline (Z2M availability),
  battery low, firmware update available (off by default; it notifies once and sends no
  reminders, not even once an acknowledgement runs out, [spec](specs/firmware-updates.md)), and
  device not following its automation (on by default; it fires at the first retry after an
  automation's tries to set an output have gone unfollowed for a set time, 10 minutes by default,
  [spec](specs/automation-not-followed.md)).
- **Rate limiting:** notify on transition to firing, on escalation to a higher level and on
  resolve, not on easing to a lower one; re-notify at most every `repeat`; global per-user
  cap (`max_notifications_per_hour`): pushes past it are dropped, and the next push that goes out
  says how many were.
- **Delivery:** Web Push to each opted-in user's subscriptions; per-user mute per rule or
  location (a location includes the locations inside it). A subscription's endpoint must be on
  a browser push service (FCM, Mozilla, Apple or WNS), checked when it is added and before each
  send, which follows no redirect; each user keeps their 10 newest. Subscriptions whose endpoint
  returns 404/410, or is not on a push service, are deleted
  ([spec](specs/push-endpoints.md)).
- **Acknowledging:** an operator acknowledges a firing alert for the whole site, until it
  clears or for a time: no reminders, and no push for an escalation below critical, until it
  escalates to critical, ends or the time runs out, which sends one reminder. Until then it is
  dismissed from the home page's banner, the device cards, the navigation badge and the tab
  title, and stays on the Alerts page ([spec](specs/alerts-ack.md)).
- **Unplaced devices:** while locations are managed in Sensable, a device in Zigbee2MQTT's list with
  no location raises no alerts, and the alerts it had end silently, until an admin places it
  ([spec](specs/alerts-unplaced-devices.md)).
- **Per device:** an admin can give a device its own setting of a rule (on or off, its own
  levels) or of a built-in alert (on or off, severity, battery-low's percent), in place of the
  site's, or turn every alert off for it while it stays visible
  ([spec](specs/alerts-per-device.md)). Re-evaluation after any change also raises `offline`
  for a device already offline once it is on for that device.
- Alert state survives restarts (persisted), and a restart doesn't re-fire active alerts.

### Rules and scheduled events on controls

`automations.Automations` sets a device's on/off property (an **output**) from sensor
readings and scheduled events, while device control is on ([spec](specs/automations.md),
[events spec](specs/scheduled-events.md),
[ADR-0027](adr/0027-rules-act-while-true-with-a-winner-a-fallback-and-a-pause.md),
[ADR-0034](adr/0034-scheduled-events-and-sends-that-keep-trying.md)). Each rule reads one
numeric property, below or above a value, held for a time, and asks for on or off. Each event
sets on or off once, at a time or at sunrise or sunset plus an offset (`sun.py`, from the site's
optional latitude and longitude), on chosen days in the site's time zone (`schedule.py`).

- **Wanted value:** none while paused; the output's fallback while any of its rules reads a
  quiet sensor (removed, offline or stale, as for alerts, until its next report); else the
  value the holding rules agree on, or the output's winner when they disagree; else the
  scheduled value; else none.
- **Scheduled value:** each tick takes the latest occurrence since `events_through`, looking
  back at most 7 days, stores it with an `automation.event` audit row and ends any pause. It
  stays until the device has it, a hand switch, an app command, the next occurrence, a save
  without events, a delete or control off. A change to the time zone or location (the stored
  `schedule.basis`) takes nothing already past.
- **Sending:** through `Transports.write` and `CommandTracker`, audited as `automation.set`
  first. A value the device does not follow is tried again 1, 2, 4, 8, 16 and then every 30
  minutes after the last try started, whatever the device reports; a new value, following, a
  save, the first report after quiet and startup start over. Each output answers
  `trying_since` and `tries`.
- **Hand switch:** `Ingest` asks the engine before the tracker and the merge whether a report
  changes the output to a value no Sensable command asked for; if so, the output pauses for its
  pause length, stored with an `automation.pause` audit row. A command through the command
  route, or Resume, ends the pause.
- **When:** after reports and availability changes from the devices involved, every 30 s, on
  a save, a resume and at startup; occurrences are taken only on a tick, at startup and on a
  save. Rules, events, settings, pauses and scheduled values are stored (`automation_outputs`,
  `automation_rules`, `automation_events`); hold progress and tries are in memory.

## 7. Auth: proxy evaluation

Requirement recap: third-party IdPs only, email allowlist in config, unauthenticated traffic
never reaches the app, app gets a *verifiable* identity.

| | **Pomerium** (proposed) | oauth2-proxy + Caddy | OIDC in the app |
|---|---|---|---|
| Unauth traffic reaches app | No | No | Yes |
| Identity to app | `X-Pomerium-Jwt-Assertion`, ES256-signed, verify via JWKS at `/.well-known/pomerium/jwks.json`, check `aud` = route host | Headers (unsigned) or forwarded IdP ID token (signed, verify against IdP JWKS; not available for GitHub, which is OAuth2 not OIDC) | Native session |
| Allowlist | Policy (PPL) rendered from config | `authenticated-emails-file` | App code |
| TLS / ACME | Built-in autocert (Let's Encrypt), HSTS header by default | Caddy (excellent) | Caddy |
| Multiple IdPs | One IdP per Pomerium instance in open-source core | One provider per instance | Easy |
| Containers | 1 | 2 | 1 + Caddy |
| Per-route policy (e.g. Z2M frontend admin-only) | Yes, first-class | Awkward (second instance) | N/A |

**Decision: Pomerium** ([ADR-0005](adr/0005-auth-pomerium-pluggable-idp.md)). The IdP is a config
block: Google, GitHub, Microsoft Entra, Okta, Auth0 natively, or any generic OIDC issuer (Keycloak,
Authentik, Zitadel). One IdP per Pomerium instance; several logins at once are done by pointing
Pomerium at a federating broker, documented. It matches the requirement that the app sees nothing
unauthenticated, gives a signed per-request assertion the app can verify cheaply, handles TLS
itself, and per-route policy covers the admin-only Z2M frontend in the same config.

Notes:
- **Self-hosted authenticate service.** Without `authenticate_service_url`, Pomerium uses its
  hosted authenticate service and its own IdP. We set it explicitly so login goes only to *your*
  IdP client. That costs a second hostname (e.g. `auth.example.com`) on the same cert/IP.
- **Defense in depth:** the app verifies the JWT on every request (signature, `iss`, `aud`,
  `exp`) **and** re-checks the email against the same allowlist. A misconfigured proxy policy
  then fails closed rather than open. The JWKS is fetched from Pomerium over the internal
  network and cached.
- **Multiple IdPs.** Cheapest options, in order: (a) pick one IdP (most DIY users have a
  Google account; GitHub is a fine alternative); (b) use a hosted broker (Auth0/Okta free tier)
  as the single upstream, which offers several social logins and is still third-party;
  (c) a second Pomerium authenticate route per IdP, which is fiddly. Recommend (a) by default
  and document (b).
- **App-side interface.** `IdentityProvider.verify(request) -> Principal(email, sub, roles)`
  with implementations `PomeriumJWT`, `OAuth2ProxyIDToken`, and `LanTrustedNone` (single local
  user, refuses to start if bound to a non-private address).

### PWA behind the proxy

| Concern | Behavior / mitigation |
|---|---|
| Manifest fetch | Browsers fetch the manifest **without credentials** by default, so it would get a login redirect and install would fail. Fix: serve `manifest.webmanifest` and icons on a public, unauthenticated Pomerium route, or use `<link rel="manifest" crossorigin="use-credentials">`. Plan: public route, because iOS handling of `use-credentials` has been inconsistent. The app serves the manifest itself, with the site name and the description and theme color set under **Admin → Site**; it needs no session there either, so anyone who can reach Sensable can read those three values ([site-settings.md](specs/site-settings.md)). Icons an admin sets are served under `/icons/site/`, inside the same public `/icons/` prefix ([app-icons.md](specs/app-icons.md)). |
| Service worker script | Same-origin fetch with cookies. If the session has expired, the update check gets a redirect, which the SW spec treats as a failure. The installed SW keeps running; it updates after the next login. Harmless. |
| Service worker update | A new build changes the precache manifest. The browser looks for it on a navigation, and the page asks each time its event stream opens (`checkForUpdate` in `web/src/lib/sw-update.ts`), which a blue/green cutover makes happen ([client-follows-cutover.md](specs/client-follows-cutover.md)). It then installs the new worker, which `skipWaiting()`s and claims open pages. The page reloads itself on `controllerchange` (`reloadOnServiceWorkerUpdate` in `web/src/lib/sw-update.ts`), so a tab left open across a deploy runs the new version without a manual reload. The first load of an uncontrolled page does not reload: there the controller change is the initial claim, not an update. |
| API calls after session expiry | `fetch()` follows the redirect to a cross-origin IdP and fails (CORS). The client treats any opaque redirect / 401 from `/api/*` as "session expired" and does a top-level navigation to re-auth. If the IdP session is still alive this is a silent bounce. |
| Session lifetime | Pomerium `cookie_expire` raised from its default to ~30 days (configurable) so an installed PWA doesn't log out daily; access is still revocable instantly by removing the user from the allowlist (the app re-checks on every request). |
| Push delivery | Outbound from app to push service, so the proxy is not involved. Tapping a notification opens the PWA; if the session expired, the user re-auths first. |
| Push subscribe/unsubscribe | Normal authenticated `POST`/`DELETE` to `/api/v1/me/push-subscriptions`. |
| iOS | Web Push only for a PWA added to the Home Screen, iOS/iPadOS 16.4+, permission requested from a user gesture. iOS standalone PWAs keep cookies separate from Safari, so the user logs in once inside the installed app. Documented in the README. |
| CSRF | Session cookie is Pomerium's (`SameSite=Lax`, `Secure`, `HttpOnly`). The app additionally requires a custom header (`X-Requested-With`) plus `Origin` check on state-changing requests, which is the OWASP-recommended pattern for SPAs. |

## 8. Exposure options

| Option | Pros | Cons |
|---|---|---|
| **Direct 443 (+80 for ACME) port forward** (proposed default) | End-to-end TLS, no third party in the data path, Pomerium autocert just works | Needs a public IPv4 (not CGNAT) or IPv6; reveals home IP; needs DDNS if IP is dynamic |
| Cloudflare Tunnel | No inbound ports, works behind CGNAT, hides IP, DDoS absorption, free | Cloudflare terminates TLS (sees plaintext); domain must use Cloudflare DNS; ACME needs DNS-01 |
| Behind the host's existing reverse proxy | Shares 80/443 with other sites on the host; no third party | The proxy terminates TLS and sees plaintext; the proxy must be a container on a shared Docker network |
| Cloudflare Access (in front of Pomerium, `jwt-header`) | Multiple IdPs free, signed `Cf-Access-Jwt-Assertion` JWT | Auth moved to a SaaS; same TLS-termination caveat. Supported as the `jwt-header` verifier |
| Tailscale Funnel | No inbound ports, TLS ends on your host | `*.ts.net` hostnames only, so no custom domain; bandwidth-limited |
| Tailscale (no Funnel) / VPN only | Not Internet-facing at all | Every device needs the client; harder for non-technical users |

**Decision:** setup asks which; all three are supported
([ADR-0006](adr/0006-exposure-direct-or-cloudflare-tunnel.md)). Direct 443 if you have a routable
IP (end-to-end TLS); Cloudflare Tunnel (`cloudflared` in its own compose profile) for CGNAT; the
host's existing reverse proxy (`compose.proxy.yaml`) when another site already holds 80/443. Z2M
frontend is never on the public route either way; it binds to loopback by default, or to a LAN
address the operator sets, with an admin-only Pomerium route as an option.

## 9. Security baseline (ASVS L2 as checklist)

- Only the proxy publishes ports to the Internet; the Z2M frontend (`zigbee` profile) also has a
  port, but only on loopback or on a LAN address the operator sets
  ([ADR-0007](adr/0007-z2m-frontend-lan-only.md)). With `SENSABLE_TLS=proxy`, the operator's own
  proxy takes the proxy's place. Every other service is on internal networks only, except
  Mosquitto when the operator loads `compose.generic-lan.yaml`
  ([ADR-0036](adr/0036-mqtt-on-the-network-for-generic-gateways.md)).
- Mosquitto: `allow_anonymous false`, password file generated by setup, ACLs:
  `zigbee2mqtt` rw `zigbee2mqtt/#`; `sensable` read `zigbee2mqtt/#`, write device commands
  (`zigbee2mqtt/+/set`, `+/+/set` and `+/+/+/set`, which cover names with up to two `/`)
  and seven bridge requests, `zigbee2mqtt/bridge/request/permit_join`,
  `zigbee2mqtt/bridge/request/device/remove` ([ADR-0015](adr/0015-pairing-from-the-zbui-ui.md)),
  `zigbee2mqtt/bridge/request/device/rename`
  ([ADR-0016](adr/0016-rename-devices-from-the-zbui-ui.md)),
  `zigbee2mqtt/bridge/request/device/interview` and
  `zigbee2mqtt/bridge/request/device/configure`
  ([ADR-0022](adr/0022-device-administration-from-the-zbui-ui.md)),
  `zigbee2mqtt/bridge/request/device/ota_update/check` and
  `zigbee2mqtt/bridge/request/device/ota_update/update`
  ([ADR-0031](adr/0031-firmware-updates-as-a-transport-capability.md));
  `simulator` write `zigbee2mqtt/#` (dev profile only, and its account is not created in
  production setup). With the generic transport enabled, `generic` writes `<base>/+/state`,
  `<base>/+/availability` and `<base>/+/meta` and reads `<base>/+/set`, and `sensable` the
  reverse; `simulator` may read and write `<base>/#`.
- Containers: non-root, `read_only: true` root FS where the image allows, `cap_drop: [ALL]`,
  `no-new-privileges`. Coordinator passed with `devices:` only to z2m.
- Headers: HSTS (proxy), strict CSP (`default-src 'self'`; no inline scripts), `frame-ancestors
  'none'`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `X-Content-Type-Options`.
  The one exception is Swagger UI at `/api/v1/docs`, which exists only when
  `SENSABLE_API_DOCS_ENABLED=true` (development) and whose CSP allows cdn.jsdelivr.net and an
  inline script.
- Secrets in `.env` / `secrets/` (git-ignored), generated, never defaulted. Pre-commit secret
  scan (gitleaks) of staged changes, and in the local suite gitleaks scans of the head's files
  and of every commit it adds to `main`, so a secret a later commit removed is still found.
- Image vulnerability scan (Grype) in the local suite, plus dependency audits: `npm audit` for
  `web/`, `pip-audit` for the locked Python dependencies the images install and for the
  environment the suite installs. A docs-only head skips all three and runs only gitleaks. No
  SBOM is made since
  [ADR-0019](adr/0019-local-suite-attested-before-merge.md) moved every check off CI.

## 10. Standards map

| Area | Standard |
|---|---|
| API | REST, `/api/v1`, OpenAPI 3.1 served at `/api/v1/openapi.json`, RFC 9457 errors, RFC 3339 UTC timestamps, SI units, cursor pagination (`?limit=&cursor=`), filters as query params |
| Auth | OAuth 2.0 / OIDC (at proxy), JWT RFC 7519 + JWKS RFC 7517 |
| Push / PWA | RFC 8030, RFC 8291, RFC 8292; W3C Web App Manifest, Service Worker |
| Messaging | MQTT 3.1.1/5, Zigbee2MQTT conventions unchanged |
| Ops | 12-Factor, Compose Specification, OCI image labels, `/healthz` `/readyz`, JSON logs to stdout, optional Prometheus `/metrics` |
| Security | OWASP ASVS 5.0 L2, OWASP Secure Headers, SPDX license headers |
| UI | WCAG 2.2 AA |
| Process | SemVer, Keep a Changelog, Conventional Commits, MADR ADRs, GitHub flow |

## 11. Repo layout (planned)

```
app/            backend (package, tests, Dockerfile)
web/            frontend source (built into app image)
simulator/      dev-only MQTT publisher
deploy/         compose.yaml, mosquitto/, zigbee2mqtt/, pomerium/ templates
config/         sensable.example.yaml, JSON Schema
scripts/ sensable   setup / up / down / logs / backup / restore / pair / sim on|off
docs/           architecture.md, adr/, hardware-day.md, idp/<provider>.md
```

## 12. Decisions

| # | Decision | Outcome | ADR |
|---|---|---|---|
| D1 | Backend | Python 3.15 + FastAPI | [0002](adr/0002-backend-python-fastapi.md) |
| D2 | Frontend | Svelte 5 + Vite SPA, Workbox, uPlot | [0003](adr/0003-frontend-svelte-vite.md) |
| D3 | Storage | Pluggable: SQLite default, Postgres/TimescaleDB supported | [0004](adr/0004-pluggable-storage-sqlite-postgres-timescale.md) |
| D4 | Auth | Pomerium, IdP from config, app-side `IdentityVerifier` | [0005](adr/0005-auth-pomerium-pluggable-idp.md) |
| D5 | Exposure | Direct forward, Cloudflare Tunnel or an existing reverse proxy, chosen at setup | [0006](adr/0006-exposure-direct-or-cloudflare-tunnel.md) |
| D6 | Z2M frontend | Loopback by default, LAN address opt-in; admin-only proxy route opt-in | [0007](adr/0007-z2m-frontend-lan-only.md) |
| D7 | Zigbee channel | 25 default, configurable | [0008](adr/0008-zigbee-channel-default-25.md) |
| D8 | License | Apache-2.0 | [0009](adr/0009-license-apache-2.md) |
| D9 | Name | zbui, renamed Sensable | [0013](adr/0013-project-name-zbui.md), superseded by [0028](adr/0028-rename-to-sensable.md) |
| D10 | Device control | Built in v1, off by default | [0010](adr/0010-device-control-feature-flag.md) |
| D11 | Local TLS | Local CA generated by setup | [0011](adr/0011-local-dev-tls-local-ca.md) |
| D12 | UI layers | Automatic property views; configured panels from a built-in registry | [0014](adr/0014-property-layer-and-built-in-panels.md) |
| D13 | Pairing in the UI | Permit join and remove for admins, off by default; Z2M frontend kept | [0015](adr/0015-pairing-from-the-zbui-ui.md) |
| D14 | Renaming in the UI | Admins rename through Zigbee2MQTT's bridge API | [0016](adr/0016-rename-devices-from-the-zbui-ui.md) |
| D15 | Locations in the UI | Config seeds them; a one-way admin switch moves them to the database | [0017](adr/0017-manage-locations-from-the-zbui-ui.md) |
| D16 | Site config in the UI | Proposed: everything but `auth` and `site` moves to the UI, in four phases; `site` moves too, behind its own switch ([plan](plans/configurability.md) D3) | [0018](adr/0018-manage-site-config-from-the-zbui-ui.md) |
| D17 | Derived properties | Dew point and absolute humidity computed at ingest, stored as readings | [0020](adr/0020-derived-properties-computed-at-ingest.md) |
| D18 | Device administration | One Administration page for admins; re-interview and reconfigure through Zigbee2MQTT's bridge API, no flag | [0022](adr/0022-device-administration-from-the-zbui-ui.md) |
| D19 | Tracking what Sensable asked for | Commands resent until the device's state matches, three sends 15 s apart, in memory only; re-interview and reconfigure tracked in the background | [0023](adr/0023-track-what-zbui-asked-for.md) |
| D20 | Changing settings on devices | Part of device control, behind a transport interface (Zigbee2MQTT first); stored and tracked until a report carries the value, resent when the device reports, up to a day | [0026](adr/0026-remote-settings-behind-a-transport-interface.md) |
| D21 | Rules on controls | Rules switch an on/off property while their condition holds; a winner per output settles disagreement, a fallback covers a quiet sensor, a hand switch pauses the rules for a time and an app command ends the pause | [0027](adr/0027-rules-act-while-true-with-a-winner-a-fallback-and-a-pause.md) |
| D22 | Radios | Transport plug-ins found by discovery, one MQTT connection each; Zigbee2MQTT optional. Zigbee2MQTT and generic JSON are built; ChirpStack and The Things Network are planned ([spec](specs/transports.md) phases 4 and 5). Generic devices on the network reach the broker through an opt-in plain MQTT listener, TLS deferred | [0029](adr/0029-radios-as-transport-plug-ins.md), [0036](adr/0036-mqtt-on-the-network-for-generic-gateways.md) |
| D23 | Device IDs and property specs | Namespaced IDs (`zigbee:<ieee>`, and `lora:<DevEUI>` once a LoRaWAN transport is built); specs resolved from an admin override, then self-description, then inference | [0030](adr/0030-namespaced-device-ids-and-layered-property-specs.md) |
| D24 | Firmware updates | An optional transport capability with one update status shape, Zigbee2MQTT first; admins only, behind a flag off by default, tracked in the background; a `firmware_update` alert, off by default | [0031](adr/0031-firmware-updates-as-a-transport-capability.md) |
| D25 | Scheduled events and retries | Events set an output once at a time or at sunrise or sunset, beside its rules and below them; every automation send is tried again on one back-off until the device follows | [0034](adr/0034-scheduled-events-and-sends-that-keep-trying.md) |
| — | General-purpose scope | Config- and metadata-driven, greenhouse is an example | [0001](adr/0001-general-purpose-zigbee2mqtt-app.md), superseded by [0029](adr/0029-radios-as-transport-plug-ins.md) |
| — | Runtime baseline | Compose, Mosquitto ACLs, Z2M settings from handoff | [0012](adr/0012-compose-mosquitto-z2m-baseline.md) |
