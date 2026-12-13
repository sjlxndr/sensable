<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: README presentation, accurate security claims, and radio-neutral defaults

Status: proposed

Issues: [#263](https://github.com/sjlxndr/sensable/issues/263),
[#273](https://github.com/sjlxndr/sensable/issues/273),
[#276](https://github.com/sjlxndr/sensable/issues/276). The owner chose to do the three on one
branch (2026-12-13): they rewrite the same README lines.

## Audience

- **Readers of the README:** someone deciding from the GitHub page whether to run Sensable. They
  read the opening, the screenshots and the security model, then either try the demo or leave.
- **Readers of this spec:** whoever reviews the branch, and whoever later wonders why a README
  statement is worded narrowly. They check each statement against the stack.

## Conflicts between the constraints

1. **Short claims against exact ones.** #263 wants the README to present well, and #273 says
   three short claims say more than the stack does. Resolution: keep each claim short and put
   its exception beside it, in the same bullet. No claim is dropped to avoid an exception.
2. **A platform for any radio against one built transport.** ADR-0029 and sensable.fyi present
   Sensable as a platform whose radios are plug-ins, while Zigbee2MQTT is the only transport in
   `app/src/sensable/transports/`. Resolution: the README says Zigbee, through Zigbee2MQTT, is the
   first radio and others come as transports, and names no other radio as available.
3. **Screenshots against a UI that keeps changing.** A screenshot goes stale with the next UI
   change, and no test notices. Resolution: two screenshots only, taken from a running stack with
   the simulator's devices, so the next person can retake them the same way.

## Current behavior

1. **Opening.** `README.md` opens "A self-hosted dashboard, alerting and phone app for **Zigbee
   sensors**, built on Zigbee2MQTT", and its first feature bullet is "Any Zigbee2MQTT device".
2. **No screenshot.** The README shows an ASCII diagram and no picture of the app.
3. **Commands.** The "Everyday commands" table names `app-blue`/`app-green` in the `logs` row
   but omits `standup`, `cutover` and `retire`, and never says what blue/green is.
4. **"Only Pomerium listens on the network."** `compose.yaml` also publishes the `zigbee2mqtt`
   frontend on `${SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND:-127.0.0.1}:8080`: loopback by default,
   and a LAN address when the operator sets one (ADR-0007).
5. **"Nothing reaches the app without a verified identity."** `pomerium.py` routes
   `/manifest.webmanifest`, `/icons/` and `/favicon.ico` with
   `allow_public_unauthenticated_access`, so anyone who can reach the site reads its name,
   description and theme color (`docs/architecture.md`, "Manifest fetch"). lan-only has no
   sign-in at all.
6. **"Containers run as your user, read-only, with all Linux capabilities dropped."** The
   optional `timescale` service sets `read_only: false` and `cap_drop: []`.
7. **Zigbee-only defaults.** `BRANDING` in `app/src/sensable/site_settings.py` defaults the
   installed app's description to "Zigbee sensor monitoring and alerts", and `web/index.html`
   carries the same text as its `description` meta tag. The `description` in
   `app/pyproject.toml` and the image's `org.opencontainers.image.description` label in
   `app/Dockerfile` say "Self-hosted Zigbee2MQTT monitoring, alerting and PWA dashboard", and the
   package docstring in `app/src/sensable/__init__.py` says "sensable: self-hosted Zigbee2MQTT
   monitoring, alerting and PWA dashboard."
8. **Repository metadata.** The GitHub repository has no description, topics or homepage.

## Design

- **Opening:** "A self-hosted dashboard, alerting and phone app for your sensors. No Home
  Assistant required." A sentence after the feature list says radios are plug-ins: Zigbee,
  through Zigbee2MQTT, is the first, and the README links the transport contract,
  [transports.md](transports.md), as how another is added. The first feature bullet
  becomes "Any Zigbee2MQTT device, discovered automatically", with the rest unchanged.
- **Screenshots:** a desktop dashboard and a phone view of a location, PNG, under
  `docs/images/`, placed after the feature list. Each has alt text saying what it shows and is
  captioned as the simulator's sample devices.
- **Commands:** three rows, `standup`, `cutover` and `retire`, worded from `./sensable`'s own
  `usage`, and one sentence above the table: an upgrade starts the new version beside the
  running one (the two are `app-blue` and `app-green`) and switches over, with a way back.
- **Network:** "Pomerium is the only service that takes connections from outside the host. The
  Zigbee2MQTT frontend listens on this host's loopback address unless
  `SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND` puts it on a LAN address."
- **Internet:** the "Safe to put on the Internet" bullet says only signed-in people on the
  allowlist see devices and readings, that the app's name, description and theme color are
  public so phones can install it, and that lan-only (the local demo) has no sign-in.
- **Identity token:** the Security model's token bullet applies to every request but those
  public routes, and says lan-only sends none.
- **Containers:** the bullet keeps its claim and adds "except the optional TimescaleDB
  database, which needs a writable filesystem and Postgres's default capabilities".
- **Defaults:** the installed app's default description, and the `web/index.html` meta tag that
  shows before the app loads its settings, become "Sensor monitoring and alerts". The package
  description and the image label become "Self-hosted sensor monitoring, alerting and PWA
  dashboard", and the docstring "sensable: self-hosted sensor monitoring, alerting and PWA
  dashboard." A site whose admin saved a description keeps it; one that never did shows
  the new default.
- **Metadata,** set with `gh repo edit` once the branch is merged, so the page and the README
  agree:
  - description: "Self-hosted sensor dashboard, alerts and phone app. Zigbee through
    Zigbee2MQTT today; radios are plug-ins.";
  - homepage: `https://sensable.fyi`;
  - topics: `zigbee`, `zigbee2mqtt`, `self-hosted`, `pwa`, `sensors`, `iot`, `mqtt`,
    `monitoring`, `alerting`.

## In scope (acceptance criteria)

1. The README's opening names no radio, and its text says Zigbee through Zigbee2MQTT is the
   first radio, links the transport contract, and names no other radio as available.
2. The installed app's default description is "Sensor monitoring and alerts":
   `test_site_settings.py`'s default-branding assertions expect it, and fail on the old text.
   `web/index.html`'s description meta tag carries the same text.
3. The package docstring, `app/pyproject.toml`'s `description` and the image's
   `org.opencontainers.image.description` label name no radio.
4. The README's network statement names the Zigbee2MQTT frontend, its loopback default and the
   setting that moves it.
5. The README says the name, description and theme color are public, and that lan-only has no
   sign-in.
6. The README's container statement names the TimescaleDB exception.
7. The command table lists `standup`, `cutover` and `retire`, and blue/green is explained in
   one sentence.
8. The README shows two screenshots, taken from a running stack with the simulator's devices,
   each under 400 KB, with alt text.
9. Once merged, `gh repo view` shows the description, homepage and topics above.
10. CHANGELOG notes the new default description under Changed.

## Out of scope

- The code of conduct: dropped by the owner (2026-12-13) until a conduct contact exists,
  [#298](https://github.com/sjlxndr/sensable/issues/298).
- The docs index and broken anchors (#264).
- Wording on sensable.fyi, which lives in `sjlxndr/sensable-site`.

## Deferred

- `docs/architecture.md` section 1 still describes a Zigbee2MQTT-only app:
  [#299](https://github.com/sjlxndr/sensable/issues/299), next to #264's docs pass.

## Assumptions

- The image label, `app/pyproject.toml` and `web/index.html` carry the same Zigbee-only default
  as the two places #276 names, so they change with it.
- The web tests that use "Zigbee sensor monitoring and alerts" as a fixture value
  (`branding.test.ts`, `SiteSettings.test.ts`, `Admin.test.ts`) assert no default and keep it.
  `test_e2e.py` saves the default back after renaming the description, so it saves the new one.
- `docs/specs/site-settings.md` records the default as it was when that spec was written and
  keeps it.
- Screenshots are in the light theme, which GitHub shows on either theme.
- The metadata is set after the merge rather than before, so the repository page never
  describes a README that is not on `main` yet.
