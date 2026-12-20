# Plan: make everything configurable

Status: steps 1 to 5 of the order of work are done. What is left is step 6 (U3) and the items marked
open in the inventory (O2, O3, O6, U1, T2). A done item's third column names the pull request that
did it; its earlier text is in the plan's history.

## Audience

* **The owner and the session working through this plan with them.** They settle the open
  decisions in order, mark each item's disposition, and cut items into specs.
* **Whoever writes an item's spec.** They take the item's current location, its proposed
  target and the conflicts it touches from here, and link the spec back.
* **Operators** who want to know whether a setting exists yet, and where it lives.

## Goal

The requirement as stated by the owner on 2026-12-03: **make everything configurable.**

"Everything" covers three groups, inventoried below:

1. Settings that only the terminal can change: the `./sensable` commands, `.env`, and
   `config/sensable.yaml`.
2. App settings that exist in code but have no route from `.env` to the running app.
3. Values the UI hardcodes, with no setting anywhere.

How far the goal reaches is decision D1, settled below: settable in the UI wherever someone
would plausibly change it.

The goal as set by the owner on 2026-12-05, which says what D1 and the later decisions add up
to: **run Sensable from the browser.**

Anything an operator or user would plausibly change is changed in the Sensable UI: who can use it,
what it alerts on and how loudly, what it shows and how, and which capabilities are on. A change
takes effect without a restart. A change that affects other people is recorded with who made
it. The terminal remains only for what the UI cannot safely own: bringing the stack up, its
network and identity settings, and recovery.

Done when:

1. No routine change needs `config/sensable.yaml`, `.env` or a `./sensable` command. Each area of
   the config file has moved into Sensable behind its one-way switch, and the file only seeds a
   fresh install.
2. Every on/off capability has a switch in the UI: device control, pairing, metrics, and each
   built-in alert (D8).
3. Alerts are controlled per device: severity, threshold, on or off, and snooze or acknowledge
   (D7).
4. Each user sets their own notifications and display; admins set the site's defaults.
5. A change that widens what others can do is confirmed first, audited, and shown to the other
   admins (D4, D5).
6. The UI shows controls, not explanations of where settings used to live.

Stays out: bootstrap settings (domain, TLS, ports, identity provider), because a bad edit locks
everyone out (C1); granting the admin role (D4); the API docs page and the stack's switches
(D8); translation (D6); values that are not real choices (C6).

## Relation to existing decisions

* [ADR-0018](../adr/0018-manage-site-config-from-the-zbui-ui.md) already plans moving
  `config/sensable.yaml` into the UI, area by area, each with a one-way switch from the file to the
  database. Its phase 1 shipped ([device-settings.md](../specs/device-settings.md)); phases 2
  to 4 (alerts, units and retention, features) are items here, and this plan follows its
  switch-per-area mechanism rather than restating it. ADR-0018 leaves `auth` and `site` in the
  file; this goal reopens that (C2).
* [ADR-0010](../adr/0010-device-control-feature-flag.md) and
  [ADR-0015](../adr/0015-pairing-from-the-zbui-ui.md) put `features.control` and
  `features.pairing` behind host access on purpose (C3). D5 amends both: an admin now turns
  them on in the UI.
* [ADR-0007](../adr/0007-z2m-frontend-lan-only.md) keeps the Zigbee2MQTT frontend LAN-only,
  and [ADR-0008](../adr/0008-zigbee-channel-default-25.md) fixes the channel before pairing.

## Where the constraints conflict

* **C1. Bootstrap settings cannot depend on the UI.** The domain, TLS mode, ports, identity
  provider and verifier (`.env`) decide whether the UI can be reached at all. A UI edit that
  breaks one locks every admin out, with only the terminal left to fix it. Separately, the app
  container cannot apply them: setup renders them into other services' config
  (`app/src/sensable/setup.py`), and no container holds the Docker socket. Giving the app one, to
  rewrite `.env` and restart the stack, makes an admin session root-equivalent on the host.
* **C2. ADR-0018 keeps `auth` and `site` in the file because setup reads them before the app
  starts.** Setup renders the Pomerium allow and admin policies from `auth.users` (`Plan.users`
  in `app/src/sensable/setup.py`) and refuses an empty list. Users in the database would leave
  Pomerium's allowlist stale until setup re-runs; the app checks the list a second time on its
  own (`authorize` in `app/src/sensable/auth/__init__.py`). `site` binds less: setup's only
  read of it was `Plan.timezone`, which nothing it rendered used and which went with the `site`
  switch ([spec](../specs/site-area.md)); setup does not read `site.name`.
* **C3. `features` are safety opt-ins that require host access** (ADR-0010: control
  "increases the impact of a bug or stolen session"). Moving them to the UI hands that decision
  to an admin session, which is what the opt-in guards against. ADR-0018 left this open for
  its phase 4.
* **C4. Some settings destroy things when changed.** Shortening `retention` deletes data at
  the next prune. Changing `SENSABLE_ZIGBEE_CHANNEL` after pairing means re-pairing every device.
  In the UI either is one click.
* **C5. The file is the record of the config.** It can be diffed, kept in version control and
  copied to a new install. Settings in the database live only there and in backups. Every item
  moved to the UI trades that away (ADR-0018 records the same conflict).
* **C6. "Everything" against the cost of each setting.** Each setting adds validation, a
  default, tests, docs and, in the UI, a control that has to meet WCAG 2.2 AA. Some fixed
  values are not choices at all: physical constants (`derived.py`), protocol limits (Z2M's
  254 s permit-join cap), and internal timings (`asyncio.sleep(600)` for the rollup and prune
  loop in `app/src/sensable/api/app.py`). Making those configurable adds surface without adding a
  use. The disposition column below marks them "fixed", which D1 allows.
* **C7. Per-user or site-wide.** Many hardcoded UI values (default time range, theme, locale)
  are naturally per-user preferences; others (site name, retention) are site-wide. The same
  value can be both, a site default with a per-user override, as `units.temperature` is today.
  Each item picks one.
* **C8. Build-time values.** The PWA manifest's name, icons and theme color, and the HTML
  `<title>`, are fixed when the image is built (`web/vite.config.ts`, `web/index.html`).
  Making them configurable means serving the manifest from the app at run time, which the app
  does since [site-settings.md](../specs/site-settings.md) for the name, description and theme
  color, and since [app-icons.md](../specs/app-icons.md) for the icons.
* **C9. Admin sessions granting admin.** Users and roles in the UI let an admin create
  another admin, and a stolen admin session persist itself. Today that also takes host access.
* **C10. Per-device alert settings span two switches.** A device's own settings (`hidden`,
  `stale_after`) move to the database with the device-settings switch (ADR-0018 phase 1, S9);
  alert rules stay in the file until the alerts switch (S5). A per-device change to a rule
  (N9, N10, N12) belongs to both areas, so its spec decides which switch governs it, or whether
  it waits for S5.

## Defects found during the inventory

These are bugs today, not just missing settings; they come first in the order of work.

| ID | Defect | Tracked |
|---|---|---|
| X1 | `SENSABLE_AUTH_VERIFIER=jwt-header` has no way to set `SENSABLE_AUTH_JWKS_URL`, so the mode cannot start through the supported setup (found by reading, not reproduced) | [#147](https://github.com/sjlxndr/sensable/issues/147), [spec](../specs/env-passthrough.md); fixed in [#151](https://github.com/sjlxndr/sensable/pull/151) |
| X2 | App settings with no route from `.env` (table E2): they read as environment variables but only a `compose.yaml` edit reaches them | here, item E2; [spec](../specs/env-passthrough.md); fixed in [#151](https://github.com/sjlxndr/sensable/pull/151) |
| X3 | `push.muted_rules` and `push.muted_locations` are accepted by `PUT /me/preferences` and enforced in `push.py`, but no UI control sets them | here, item N1; [spec](../specs/user-prefs.md); fixed in [#154](https://github.com/sjlxndr/sensable/pull/154) |
| X4 | Variables the code reads but `.env.example` did not document. Of those this row tracked, only `SENSABLE_UID` and `SENSABLE_GID` are still left out, and they are shell-only by design. The rest are in `.env.example`: `SENSABLE_LOCAL_CERT_EXTRA_NAMES`, `SENSABLE_ZIGBEE2MQTT_DOMAIN`, `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` (which `./sensable pair` reads from `data/app.env`, not the shell; [#150](https://github.com/sjlxndr/sensable/issues/150)), and `SENSABLE_IMAGE` and `SENSABLE_VERSION` since [release-images.md](../specs/release-images.md) | here, item E1 |

## Inventory and proposed disposition

Targets: **UI (site)** is an admin setting; **UI (user)** is a per-user preference; **file**
keeps it in `config/sensable.yaml`; **env** keeps it in `.env`; **fixed** leaves it in code with
the reason given. Every disposition is a proposal until its decision or the item itself is
settled. Paths are relative to the repo root; `web/src/` and `app/src/sensable/` are written out.

### Operations (`./sensable` commands)

| ID | Command | Today | Proposed | Notes |
|---|---|---|---|---|
| O1 | `setup`, `check`, `build`, `up`, `down`, `restart` | terminal | stays terminal | C1: they manage the stack the UI runs on |
| O2 | `status`, `logs` | terminal | open: read-only status and logs in Admin | Needs the app to see other containers' health and logs without the Docker socket (C1) |
| O3 | `backup`, `restore` | terminal | open: backup download in Admin; restore stays terminal | A backup holds every secret, so a download is a high-value target |
| O4 | `pair` | terminal, and Devices > Pair devices when `features.pairing` is on | already in the UI | Admins turn pairing on with S7 ([spec](../specs/features-switch.md)) |
| O5 | `sim` | terminal, dev only | stays terminal | Dev tool |
| O6 | `ca` | terminal | open: show the CA path or offer a download on Settings in `local` mode | |

### Stack settings (`.env`)

| ID | Settings | Today | Proposed | Notes |
|---|---|---|---|---|
| E1 | All of `.env.example`, plus the variables in X4 | env | env; X4 is done but for its two shell-only variables, which stay out of `.env.example` | C1. Read-only display in the UI where useful (the channel and coordinator already show in Settings > About) |
| E2 | `Settings` fields in `app/src/sensable/config.py` with no route from `.env`: `mqtt_host`, `mqtt_port`, `mqtt_username`, `command_resend_after`, `command_max_sends`, `auth_jwt_header`, `auth_email_claim`, `auth_algorithms`, `auth_lan_cidrs`, `auth_lan_email`, `log_level`, `metrics_enabled`, `api_docs_enabled` | done ([#151](https://github.com/sjlxndr/sensable/pull/151)) | env, passed through by `render_app` into `data/app.env` and validated by setup; the three `mqtt_*` stay fixed ([spec](../specs/env-passthrough.md), Out of scope) | Fixes X2. `log_level` could later also be UI (site). `metrics_enabled` seeds the `features` area until its switch, then is UI (site) (D8) |
| E3 | `SENSABLE_SESSION_LIFETIME`, `SENSABLE_Z2M_PROXY_ROUTE` | env | env | Rendered into Pomerium's config by setup (C1) |
| E4 | `SENSABLE_ZIGBEE_CHANNEL` | env | env | C4, ADR-0008 |

### Site config (`config/sensable.yaml`)

| ID | Key | Today | Proposed | Notes |
|---|---|---|---|---|
| S1 | `site.name` | done ([#167](https://github.com/sjlxndr/sensable/pull/167)) | UI (site), behind the `site` switch (D3) ([spec](../specs/site-area.md)) | Setup does not read it; the app does, for the title and notifications |
| S2 | `site.timezone` | done ([#167](https://github.com/sjlxndr/sensable/pull/167)) | UI (site), behind the `site` switch (D3) ([spec](../specs/site-area.md)) | Read by the app for display; setup's unused copy is removed (C2) |
| S3 | `units.temperature` | done ([#181](https://github.com/sjlxndr/sensable/pull/181)) | UI (site), behind the units and retention switch ([spec](../specs/units-retention.md)) | ADR-0018 phase 3 |
| S4 | `auth.users` and roles | done ([#177](https://github.com/sjlxndr/sensable/pull/177)) | viewers and operators UI (site); admins file (D4) | C2, C9; [spec](../specs/users-in-zbui.md) |
| S5 | `alerts.defaults`, `alerts.rules`, `alerts.max_notifications_per_hour` | done ([#159](https://github.com/sjlxndr/sensable/pull/159)) | UI (site) | ADR-0018 phase 2, with its open question on rules whose device or location is removed |
| S6 | `retention.raw_messages`, `retention.readings` | done ([#181](https://github.com/sjlxndr/sensable/pull/181)) | UI (site) with a confirmation that names what will be deleted, behind the units and retention switch ([spec](../specs/units-retention.md)) | ADR-0018 phase 3, C4 |
| S7 | `features.control`, `features.pairing` | done ([#155](https://github.com/sjlxndr/sensable/pull/155)) | UI (site), behind the `features` switch (D5, D8), with metrics ([spec](../specs/features-switch.md)) | C3 |
| S8 | `devices.<x>.label` | done ([#174](https://github.com/sjlxndr/sensable/pull/174)) | UI (site), in the database under the device-settings switch (D11) | Rename changes the Zigbee2MQTT friendly name, not the label; [spec](../specs/device-labels.md) |
| S9 | `locations`, `devices.<x>.{location, hidden, stale_after, designation}`, `panels` | file until the one-way switch, then UI | done | ADR-0017, ADR-0018 phase 1 |

### Built-in alerts and notifications

| ID | Value | Where | Proposed | Notes |
|---|---|---|---|---|
| N1 | Muted rules and muted locations | done ([#154](https://github.com/sjlxndr/sensable/pull/154)) | UI (user) | Fixes X3; [spec](../specs/user-prefs.md) |
| N2 | Built-in rule names and severities ("Device offline", "No recent data", "Battery low") | done ([#159](https://github.com/sjlxndr/sensable/pull/159)) | UI (site) severities; names fixed | Folds into S5 |
| N3 | Battery-low hysteresis 5 and repeat 1 day | done ([#159](https://github.com/sjlxndr/sensable/pull/159)) | UI (site), with S5 | |
| N4 | Push rate-limit window 1 hour | `_allowed` in `app/src/sensable/push.py` | fixed | The count is already `max_notifications_per_hour` |
| N5 | Push TTL 24 h and timeout 10 s | `app/src/sensable/push.py` | fixed | Delivery mechanics, C6 |
| N6 | Defaults for a new user's notification preferences | done ([#164](https://github.com/sjlxndr/sensable/pull/164)) | UI (site) | [spec](../specs/site-settings.md), with the display preferences |
| N7 | Quiet hours, digests | absent | not wanted (D14) | A new feature rather than a setting, so outside D1; the owner decided against both |
| N8 | Critical notifications stay until dismissed | done ([#154](https://github.com/sjlxndr/sensable/pull/154)) | UI (user) | [spec](../specs/user-prefs.md) |
| N9 | Severity of a built-in alert for one device | done ([#163](https://github.com/sjlxndr/sensable/pull/163)) | UI (site), per device | D7. N2 makes them editable for the whole site only |
| N10 | Turn a built-in alert off for one device | done ([#163](https://github.com/sjlxndr/sensable/pull/163)) | UI (site), per device | D7, C10 |
| N11 | Stop one device alerting while it stays visible | done ([#163](https://github.com/sjlxndr/sensable/pull/163)) | UI (site), per device | D7 |
| N12 | A device's own threshold in place of a location or site-wide rule | done ([#163](https://github.com/sjlxndr/sensable/pull/163)) | UI (site), with S5 | D7, C10 |
| N13 | Severity tiers on one property, such as warning at 30 and critical at 35 | done ([#159](https://github.com/sjlxndr/sensable/pull/159)) | UI (site), with S5: levels within one rule (D9) | D7 |
| N14 | Snooze or acknowledge an alert | done ([#162](https://github.com/sjlxndr/sensable/pull/162)) | UI, site-wide (D10) | D7. A new feature rather than a setting, but unlike N7 it is scheduled with the alerts work |

### Display, time and units

| ID | Value | Where | Proposed | Notes |
|---|---|---|---|---|
| U1 | Range choices 6 h, 24 h, 7 d, 30 d, 1 y | `RANGES` in `web/src/lib/ranges.ts` | fixed choices; open: custom range | |
| U2 | Default range 24 h, not remembered | done ([#154](https://github.com/sjlxndr/sensable/pull/154)) | UI (user), remembered per user | [spec](../specs/user-prefs.md) |
| U3 | Only temperature converts | `convert`, `displayUnit` in `web/src/lib/format.ts` | UI (user) per unit family where Z2M reports one with a common alternative (pressure, length) | Scope to what devices report |
| U4 | Decimal places | `formatNumber` in `web/src/lib/format.ts` | fixed | C6 |
| U5 | Date and time style; number and date locale follow the browser | done ([#154](https://github.com/sjlxndr/sensable/pull/154)) | UI (user): 12 or 24 hour clock | [spec](../specs/user-prefs.md) |
| U6 | Link-quality thresholds 80 and 30 | `linkQuality` in `web/src/lib/format.ts` | fixed | |
| U7 | Properties per card (4) and their order | done ([#173](https://github.com/sjlxndr/sensable/pull/173)) | per-device setting, under the device-settings switch (D2): which properties the card shows | [spec](../specs/card-properties.md) |
| U8 | Active alerts in the banner (3) | `.slice(0, 3)` on the firing alerts in `web/src/App.svelte` | fixed | |

### Theme and branding

| ID | Value | Where | Proposed | Notes |
|---|---|---|---|---|
| T1 | Light or dark follows the OS, with no switch | done ([#154](https://github.com/sjlxndr/sensable/pull/154)) | UI (user): system, light, dark; system stays the default | The owner's UI rules require the system default; [spec](../specs/user-prefs.md) |
| T2 | Palette and accent color | custom properties in `web/src/app.css` | open: UI (site) accent color | Any color must keep WCAG 2.2 AA contrast in both themes |
| T3 | Chart line colors by position (shade colors stay so) | done ([#175](https://github.com/sjlxndr/sensable/pull/175)) | UI (site): optional color per line in a panel's settings | [spec](../specs/chart-line-colors.md) |
| T4 | Chart heights 220 and 260 px | `web/src/components/Chart.svelte`, `HEIGHT` in `web/src/panels/kinds/chart/Full.svelte` | fixed | |
| T5 | PWA name, icons, theme color; page `<title>` and description | done ([#164](https://github.com/sjlxndr/sensable/pull/164), [#352](https://github.com/sjlxndr/sensable/pull/352)) | UI (site), name from `site.name` | C8; [spec](../specs/site-settings.md); icons in [app-icons.md](../specs/app-icons.md) |
| T6 | UI language: English only, no translation layer | all routes and components | fixed (D6) | A translation layer is a project of its own |

### Limits and timings

| ID | Value | Where | Proposed | Notes |
|---|---|---|---|---|
| L1 | Panels per location 20; lines per chart 16; shaded devices 8 | `MAX_PANELS` in `app/src/sensable/device_settings.py` and `web/src/components/PanelEditor.svelte`; `MAX_LINES`, `MAX_SHADE` in `app/src/sensable/panels/kinds/chart/models.py` | fixed | Guards on request size and layout |
| L2 | Name and title lengths 60; device name 255 | `MAX_NAME` in `app/src/sensable/layout.py`, `MAX_TEXT` in `app/src/sensable/text.py`, `MAX_LENGTH` in `app/src/sensable/transports/zigbee2mqtt/naming.py` | fixed | Z2M and layout limits |
| L3 | Page sizes: devices 500, alert history 50, device events 20, raw messages 10 | `web/src/lib/state.svelte.ts`, `web/src/routes/Alerts.svelte`, `web/src/routes/Device.svelte` | fixed | |
| L4 | Chart window 366 days; raw readings up to 2 days; 9000-point raw cap | `CHART_WINDOW`, `CHART_RAW_LIMIT` in `app/src/sensable/panels/kinds/chart/route.py` | fixed | Tied to retention and rollups |
| L5 | Panel refetch 30 s, reconnect 10 s, "ago" clock 30 s, keepalive 15 s, alert tick 30 s, rollup and prune 600 s | `RELOAD_MS` in `web/src/panels/kinds/chart/Full.svelte`; `setTimeout` and `setInterval` in `web/src/lib/state.svelte.ts`; `keepalive` in `app/src/sensable/api/routes.py`; `AlertEngine.run`; `asyncio.sleep(600)` in `app/src/sensable/api/app.py` | fixed | C6 |
| L6 | Z2M request timeouts 30 and 10 s; ended commands kept 300 s | `REQUEST_TIMEOUT`, `RENAME_TIMEOUT` in `app/src/sensable/transports/zigbee2mqtt/bridge.py`; `KEEP_ENDED` in `app/src/sensable/commands.py` | fixed | |
| L7 | Permit-join choices 60, 120, 180, 254 s | `DURATIONS` in `web/src/transports/zigbee2mqtt/Pairing.svelte` | fixed | 254 is Z2M's limit |
| L8 | Running-period fallback window 7 days | `STATE_WINDOW` in `app/src/sensable/designations/kind.py` | fixed | `stale_after` already overrides it |
| L9 | Dew point and absolute humidity constants and ranges | `T_MIN`, `T_MAX`, `RH_CLAMP` and the Magnus constants in `app/src/sensable/derived.py` | fixed | Physics, C6 |

### Extensions

| ID | Value | Where | Proposed | Notes |
|---|---|---|---|---|
| K1 | One panel kind (`chart`) and one designation type (`powered_appliance`) | `app/src/sensable/panels/kinds/`, `app/src/sensable/designations/types/` and their `web/src/` twins | fixed: adding one takes code by design | [kind-add-ons.md](../specs/kind-add-ons.md) |

## Decided

* **D1. What "configurable" means** (owner, 2026-12-03): every value an operator or user would
  plausibly change is settable in the UI. Settings stay terminal-only where C1 forces it, and
  values that are not choices stay fixed with their reason here (C6). Rejected: "settable
  somewhere, `.env` or the file counting", which leaves the UI gaining little, and "literally
  every value", which adds settings with no use and pushes against C1.
* **D2. How site-wide settings reach the UI** (owner, 2026-12-03): one admin "Site settings"
  page. A setting with no `config/sensable.yaml` key today (N6, and T5's icons, theme color and
  description) goes straight to the database, with today's hardcoded value as its default, and
  gets no file key. T5's name follows `site.name` (S1), from the file until the `site` switch.
  Settings that belong to one device or one panel are not on this page: U7 and S8 join the
  existing device-settings switch, and T3 is a field in a chart panel's settings. A setting that
  is in the file today (S1 to S3, S6) moves with its area's own one-way switch, as ADR-0018
  decided. Rejected: one switch for every file-backed area, which reverses ADR-0018 and waits on
  every area's UI; and file keys for the new settings too, which keeps the file the whole record
  (C5) at about twice the work per setting.
* **D3. `site` moves to the UI** (owner, 2026-12-03): `site.name` and `site.timezone` move to
  the Site settings page behind one one-way switch for the `site` area; the file seeds them
  until the switch. This supersedes ADR-0018's exclusion of `site`, whose reason (C2) does not
  hold for it. The unused `Plan.timezone` in `app/src/sensable/setup.py` comes out in the same
  change. Rejected: keeping `site` in the file, which leaves the site name terminal-only.
* **D4. Users and roles** (owner, 2026-12-03): viewers and operators are managed in the UI;
  admins stay in `config/sensable.yaml`, so granting admin still takes host access (C9). Both checks
  stay: the app updates Pomerium's allowlist when a user is added or removed, and still checks
  the list itself. Consequences the item's spec settles: it carries a Threat model, since the
  app gains a write path into the proxy's policy; it decides how the app hands Pomerium the list
  without write access to the rest of Pomerium's config; and it accepts that a stolen admin
  session can add an operator, which the UI should make visible to the other admins. Rejected:
  keeping everyone in the file (adding a viewer needs the terminal), the app alone enforcing
  the list (the proxy would admit any account at the identity provider), and every role in the
  UI (an admin session could mint admins).
  How the list reaches Pomerium (owner, 2026-12-05), which is how "the app updates Pomerium's
  allowlist" above is carried out: the app writes only the list of users and roles, and a
  separate renderer container renders Pomerium's config from that list and setup's non-secret
  inputs, which hold the file's admins. The app never writes Pomerium's config; setup, which
  wrote it before, renders the same thing. Rejected: the app writing Pomerium's config itself,
  which would let a stolen admin session change its identity provider, TLS and routes.
* **D5. `features` move to the UI** (owner, 2026-12-03): admins turn `features.control` and
  `features.pairing` on and off on the Site settings page, behind the `features` area's one-way
  switch (D2, ADR-0018 phase 4). Both stay off by default, so a fresh install behaves as today.
  This amends ADR-0010 and ADR-0015, which put the opt-in behind host access (C3): a stolen
  admin session can turn on device control. The item's spec carries a Threat model for that, and
  the UI makes a change visible to the other admins, as for D4. Rejected: keeping both in the
  file, and removing the flags so that role alone gates the features, which leaves no off
  switch.
* **D6. Translation is out of scope** (owner, 2026-12-03): the UI stays English-only; a
  translation layer would be a feature of its own, like N7, not a setting. Rejected: string
  catalogs across every component, the service worker and server-built notifications, for a
  second language nobody has asked for.
* **D7. Alert control per device, in the UI** (owner, 2026-12-04): told what the file allows
  today, the owner said "Those limits are problematic. I need to be able to control them from
  the UI." The limits are N9 to N14: a device's own severity, threshold and on or off for each
  alert, without hiding the device; severity tiers on one property; and snoozing or
  acknowledging an alert.
* **D8. Every app-level on/off switch in the UI** (owner, 2026-12-04): "I want the switch in
  the UI", then "I want all switches in the UI". Asked which, the owner chose every app-level
  switch: `features.control` and `features.pairing` (D5), `metrics_enabled`, and the built-in
  alerts' on/off settings in `alerts.defaults` (`offline`, and a null `stale_after` or
  `battery_low`). It moves S7 ahead of the alerts work and adds metrics to the `features` area.
  The built-in alerts' switches go with `alerts.defaults`, under the alerts area's own switch
  (ADR-0018), as the first part of step 3. The `features` section sits on the Admin page
  until the Site settings page exists (step 4), which amends D5's placement. Rejected, by the
  owner: the development-only API
  docs page, which loads third-party script onto Sensable's origin and stays a `.env` setting; and
  the stack's switches in `.env` (`SENSABLE_Z2M_PROXY_ROUTE`, `SENSABLE_ZIGBEE_RTSCTS`), which need
  Docker access from the app (C1).
* **D9. Warning and critical levels within one rule** (owner, 2026-12-05): a threshold rule has
  a warning level and a critical level on the same property, and an admin turns each level on
  or off and sets its value. One alert per device and rule escalates from warning to critical
  and back as the value crosses the levels, and clears once the value is back past every level
  that is on. Rejected: two rules for the two levels, which fires two alerts about one reading.
* **D10. Acknowledge an alert for the whole site** (owner, 2026-12-05): acknowledging an active
  alert stops its reminders for everyone, until it clears or for a chosen time, and the alert shows
  when it was acknowledged, and by whom when more than one user can see alerts (owner, 2026-12-05).
  It notifies again when it escalates to critical (D9), when it clears and fires again, or when the
  chosen time runs out while it is still active. Acknowledging also dismisses it from the home page;
  it stays on the Alerts page (owner, 2026-12-06). Rejected: a per-user snooze, which overlaps N1's
  mutes and leaves no one able to see that an alert is being handled, and both together.
* **D11. Device labels in Sensable's database** (owner, 2026-12-05): a device's label moves into
  Sensable's database under the device-settings switch, seeded once from `devices.<x>.label`,
  including on an install whose device settings are already switched, so the names shown do not
  change. Renaming in Zigbee2MQTT (ADR-0016) stays as it is. This supersedes ADR-0016's
  rejection of a sensable-only label; a new ADR records it. Rejected: retiring labels so the
  Zigbee2MQTT name is the only one (a rename changes MQTT topics, breaking other subscribers and
  rules by name), and leaving labels file-only (the file would still set a routine value).
* **D12. Status, logs, backup and the local CA stay outside this goal** (owner, 2026-12-06):
  O2, O3 and O6 read the stack or recover it rather than change a setting, so the goal is met
  without them. Each stays open, to be decided as a feature of its own.
* **D13. Unplaced devices raise no alerts** (owner, 2026-12-06): while locations are managed in
  Sensable, a device that still needs a location raises no alerts, built-in or rule, until an admin
  places it ([spec](../specs/alerts-unplaced-devices.md)).
* **D14. No quiet hours or digests** (owner, 2026-12-19): Sensable holds no notification back by
  time of day and does not batch notifications into a summary; each push goes out as its
  alert event happens, within the per-person hourly cap. N7 is closed by this.

## Open decisions

None at the plan level. Of the items marked "open" in the inventory, U1 and T2 have no step yet, and
O2, O3 and O6 are outside this goal (D12); each is settled when its turn comes.

## Order of work

Steps 1 to 5 are done; step 6 is not started.

1. Done. **Wiring fixes:** X1 ([#147](https://github.com/sjlxndr/sensable/issues/147)) and E2; X4 is
   done. Small, and no decision depends on them.
2. Done. **Per-user preferences:** N1, N8, U2, U5, T1.
3. Done. **S7 with metrics, behind the `features` switch (D8); then ADR-0018 phase 2, alerts:** S5
   with N2, N3, the built-in alerts' on/off switches, and N9 to N14 (D7).
4. Done. **Site settings page (D2):** N6 and T5 first; S1 and S2 behind the `site` switch (D3); S3
   and S6 with their ADR-0018 switch. Alongside it, U7 and S8 join the existing device-settings
   switch, and T3 joins the chart panel's settings.
5. Done. **Security-weighted work:** S4 (D4). O2 and O3 are outside this goal (D12).
6. **Larger features, each decided on its own:** U3. N7 was decided against (D14).

## Assumptions

* The inventory is from `main` at 49ec55d on 2026-12-03; rows N9 to N14 are from `main` at
  af06fd6 on 2026-12-04. The done marks and the paths in L2, L6 and L7 are from `main` at
  8cf6ddc on 2026-12-19.
* N14 is among D7's limits, and goes with the alerts work in step 3 rather than step 6, because
  it was one of the limits put to the owner; it is a new feature, which D1 alone would leave
  outside the goal, as it does N7.
* An item marked "fixed" stays in code with its reason here; it is not dropped from the plan,
  so a later need can reopen it.
