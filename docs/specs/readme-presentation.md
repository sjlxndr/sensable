<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: README presentation, accurate security claims, and radio-neutral defaults

Status: implemented (PR #300)

Issues: [#263](https://github.com/sjlxndr/sensable/issues/263),
[#273](https://github.com/sjlxndr/sensable/issues/273),
[#276](https://github.com/sjlxndr/sensable/issues/276). The owner chose to do the three on one
branch (2026-12-13): they rewrite the same README lines. The PR closes #273 and #276 and refers
to #263, which closes once the repository metadata is set after the merge.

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
   only radio available today, and names the others as planned.
3. **Screenshots against a UI that keeps changing.** A screenshot goes stale with the next UI
   change, and no test notices. Resolution: two screenshots only, and the README says how they
   were taken (the lan-only demo with the simulator), so the next person can retake them the
   same way.

## Current behavior

1. **Opening.** `README.md` opens "A self-hosted dashboard, alerting and phone app for **Zigbee
   sensors**, built on Zigbee2MQTT", and its first feature bullet is "Any Zigbee2MQTT device".
2. **No screenshot.** The README shows an ASCII diagram and no picture of the app.
3. **Commands.** The "Everyday commands" table names `app-blue`/`app-green` in the `logs` row
   but omits `standup`, `cutover` and `retire`, and never says what blue/green is.
4. **"Only Pomerium listens on the network. It handles HTTPS and sign-in and only forwards
   requests from allowlisted users."**
   - `compose.yaml` also publishes the `zigbee2mqtt` frontend on
     `${SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND:-127.0.0.1}:8080`: loopback by default, and a LAN
     address when the operator sets one (ADR-0007).
   - Under `SENSABLE_TLS=proxy`, `compose.proxy.yaml` gives Pomerium no host port: the
     operator's reverse proxy reaches it over a shared Docker network. Under `tunnel`,
     `cloudflared` dials out to Cloudflare. In both, HTTPS ends in front of Pomerium (`_listen` in
     `app/src/sensable/pomerium.py`).
   - lan-only has no sign-in.
5. **"Nothing reaches the app without a verified identity."** `pomerium.py` routes
   `/manifest.webmanifest`, `/icons/` and `/favicon.ico` with
   `allow_public_unauthenticated_access`, so anyone who can reach the site reads its name,
   description and theme color (`docs/architecture.md`, "Manifest fetch"). lan-only has no
   sign-in at all.
6. **"Each request carries a signed identity token. The app verifies it (signature, issuer,
   audience, expiry) and re-checks the allowlist."** In `app/src/sensable/api/app.py`, only the
   routes that depend on `require(...)` check identity; the web app's files (`/assets` and the
   `spa` catch-all) and the health routes are gated by Pomerium alone. Under `jwt-header` the
   issuer is checked only when one is set. Under lan-only, `authorize` takes the identity's
   `trusted_roles` and re-checks no allowlist. The API's description (`/api/v1/openapi.json`,
   and `/api/v1/docs` where enabled) and `/metrics` carry no identity check in the app either;
   every route in `app/src/sensable/api/routes.py` does.
7. **"Containers run as your user, read-only, with all Linux capabilities dropped."** The
   optional `timescale` service sets `read_only: false` and `cap_drop: []`. It keeps the user
   and `no-new-privileges` from `x-hardening`; every other service keeps all four.
8. **Zigbee-only defaults.** `BRANDING` in `app/src/sensable/site_settings.py` defaults the
   installed app's description to "Zigbee sensor monitoring and alerts", and `web/index.html`
   carries the same text as its `description` meta tag. The `description` in
   `app/pyproject.toml` and the image's `org.opencontainers.image.description` label in
   `app/Dockerfile` say "Self-hosted Zigbee2MQTT monitoring, alerting and PWA dashboard", and the
   package docstring in `app/src/sensable/__init__.py` says "sensable: self-hosted Zigbee2MQTT
   monitoring, alerting and PWA dashboard."
   - `SiteSettings.update` stores the whole branding area whenever either value changes, so a
     site whose admin saved only the theme color has the old description stored too, and
     `start` prefers it to `BRANDING`.
9. **Repository metadata.** The GitHub repository has no description, topics or homepage.

## Design

- **Opening:** "A self-hosted dashboard, alerting and phone app for your sensors. No Home
  Assistant required." The first feature bullet becomes "Any Zigbee2MQTT device, discovered
  automatically", with the rest of it unchanged. A short paragraph after the feature list says
  radios are plug-ins (transports): Zigbee, through Zigbee2MQTT, is the one available today;
  generic JSON over MQTT, ChirpStack and The Things Network are planned. It links
  `docs/specs/transports.md` for how a transport is added.
- **Screenshots:** a desktop view of the home page and a phone view of a location, PNG, under
  `docs/images/`, placed after the feature list, light theme. Each has alt text saying what it
  shows. One caption says they show the lan-only demo with the simulator's sample devices, and
  that their day of history was generated from the simulator's weather model.
- **Commands:** three rows, `standup`, `cutover` and `retire`, worded from `./sensable`'s own
  `usage`. One sentence under the table: `build`, then `up`, upgrades in place; for an upgrade
  with a way back, `standup` builds the new version and starts it beside the running one (the
  two run as `app-blue` and `app-green`), `cutover` switches to it, and a `cutover` back returns
  to the old one until `retire` removes it, linking ADR-0032.
- **Network:** "Pomerium is the only part of Sensable that takes connections from outside the
  host." The same bullet says: under `local` and `acme` it publishes ports 80 and 443; under
  `tunnel` `cloudflared` dials out to Cloudflare, and `docs/exposure.md` has those ports bound
  to loopback; under `proxy` it publishes none, and your own reverse proxy reaches it over a
  shared Docker network. Under `tunnel` and `proxy`, HTTPS ends in front of Pomerium. The
  Zigbee2MQTT frontend listens on this host's loopback address unless
  `SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND` puts it on a LAN address. What Pomerium lets through
  without sign-in is the Internet bullet's to say.
- **Internet:** the "Safe to put on the Internet" bullet says only signed-in people on the
  allowlist see devices and readings, that the site's name, description and theme color are
  public so phones can install the app, and that the lan-only demo has no sign-in.
- **Identity token:** Pomerium signs an identity token onto each request it forwards. The app
  checks it on every route that serves data (signature, audience and expiry, and the issuer where
  one is set) and re-checks the allowlist, so a proxy misconfiguration fails closed for your
  data. The rest, such as the web app's own files, the API's description and `/metrics`, relies
  on Pomerium's check alone. lan-only sends no token: the app treats a request from the private
  networks it is set up for as the admin's, and refuses any other.
- **Containers:** the bullet keeps its claim and adds "except the optional TimescaleDB
  database, which runs with a writable filesystem and Docker's default capabilities".
- **Defaults:** the installed app's default description, and the `web/index.html` meta tag that
  shows before the app loads its settings, become "Sensor monitoring and alerts". The package
  description and the image label become "Self-hosted sensor monitoring, alerting and PWA
  dashboard", and the docstring "sensable: self-hosted sensor monitoring, alerting and PWA
  dashboard." A site with no stored branding shows the new default. A site with stored branding
  keeps its stored description, which is the old default wherever an admin saved only the theme
  color; the CHANGELOG entry says to change it under **Admin → Site**.
- **Metadata,** set with `gh repo edit` once the branch is merged, so the page and the README
  agree. #263 stays open until then:
  - description: "Self-hosted sensor dashboard, alerts and phone app. Zigbee through
    Zigbee2MQTT today; radios are plug-ins.";
  - homepage: `https://sensable.fyi`;
  - topics: `zigbee`, `zigbee2mqtt`, `self-hosted`, `pwa`, `sensors`, `iot`, `mqtt`,
    `monitoring`, `alerting`.

## In scope (acceptance criteria)

1. The README's first sentence names no radio. The radios paragraph names Zigbee through
   Zigbee2MQTT as the only radio available, names the planned ones as planned, and links
   `docs/specs/transports.md`.
2. The installed app's default description is "Sensor monitoring and alerts":
   `test_site_settings.py`'s default-branding assertions expect it, and fail on the old text.
3. A test fails when `web/index.html`'s description meta tag differs from `BRANDING`'s
   description.
4. The package docstring, `app/pyproject.toml`'s `description` and the image's
   `org.opencontainers.image.description` label name no radio.
5. The README's network bullet says what takes outside connections under each of `local`,
   `acme`, `tunnel` (with the ports bound to loopback) and `proxy`, and names the Zigbee2MQTT
   frontend, its loopback default and the setting that moves it. It makes no claim about which
   requests Pomerium forwards.
6. The README says only allowlisted, signed-in people see devices and readings, that the name,
   description and theme color are public, and that lan-only has no sign-in.
7. The README's token bullet says the app checks the token on the routes that serve data,
   names the issuer as checked where set, says the rest relies on Pomerium alone, and says
   lan-only sends no token and admits only its private networks.
8. The README's container statement names the TimescaleDB exception.
9. The command table lists `standup`, `cutover` and `retire`, and one sentence says how they
   differ from `build` then `up`, and links ADR-0032.
10. The README shows a desktop home page and a phone location view, taken from the lan-only
    demo with the simulator, each under 400 KB, each with alt text, and captioned as the
    simulator's sample devices. The README says they were taken from the "Try it first" demo,
    so they can be retaken the same way, and that their history was generated. Neither shows an
    email address or a host name other than `sensable.localhost`.
11. CHANGELOG notes the new default description under Changed, and says how a site with the
    old one stored changes it.
12. The PR body refers to #263 rather than closing it. After the merge, `gh repo view` shows the
    description, homepage and topics above, and #263 is closed then.

## Out of scope

- The code of conduct: dropped by the owner (2026-12-13) until a conduct contact exists,
  [#298](https://github.com/sjlxndr/sensable/issues/298).
- The docs index and broken anchors (#264).
- The same port over-claim in `compose.yaml`'s header comment, `docs/architecture.md` section 9
  and that file's "Docker host" diagram label:
  [#301](https://github.com/sjlxndr/sensable/issues/301).
- Wording on sensable.fyi, which lives in `sjlxndr/sensable-site`.

## Deferred

- `docs/architecture.md` section 1 still describes a Zigbee2MQTT-only app:
  [#299](https://github.com/sjlxndr/sensable/issues/299), next to #264's docs pass.

## Assumptions

- The image label, `app/pyproject.toml` and `web/index.html` carry the same Zigbee-only default
  as the two places #276 names, so they change with it.
- A stored description equal to the old default is left alone rather than migrated: an admin
  may have chosen it, and the stored row cannot say.
- The web tests that use "Zigbee sensor monitoring and alerts" as a fixture value
  (`branding.test.ts`, `SiteSettings.test.ts`, `Admin.test.ts`) assert no default and keep it.
  `test_e2e.py` saves the default back after renaming the description, so it saves the new one.
- `docs/specs/site-settings.md` records the default as it was when that spec was written and
  keeps it.
- Screenshots are in the light theme, which GitHub shows on either theme, at the default
  24-hour range.
- A fresh demo has no history, so a day of temperature and humidity readings was written into
  the scratch stack's database from `Environment` in `simulator/src/sensable_sim/sim.py` at
  speed 1, joining the live simulator at speed 1, with the plug at its simulated 45 W. The
  caption says so. The scratch stack ran under its own Compose project, image tag and loopback
  ports.
- The metadata is set after the merge rather than before, so the repository page never
  describes a README that is not on `main` yet.
- No Threat model: the change adds no input from anyone but the owner; it rewords docs, changes
  a default string and adds images.
