# Architecture (draft for review)

Status: **draft, for review before building.** Decisions marked *Proposed* become ADRs in
`docs/adr/` (MADR) once accepted.

## 1. What this is

A self-hosted, general-purpose **Zigbee2MQTT monitoring and control app**: it ingests any
device Zigbee2MQTT publishes, stores readings, evaluates alert rules, and serves an
authenticated, installable (PWA) web UI with Web Push.

It is **not a greenhouse app.** The greenhouse is the first deployment and the worked
example in the docs. Nothing domain-specific lives in code:

| Concept | Generic model | Greenhouse example (config only) |
|---|---|---|
| Device | Any Zigbee2MQTT device, discovered from `zigbee2mqtt/bridge/devices` | `greenhouse_th`, `outdoor_th`, `greenhouse_plug` |
| Location / group | User-defined, hierarchical labels | "Greenhouse", "Porch (ambient)" |
| Property | Any Z2M `exposes` entry (numeric, binary, enum, …) | `temperature`, `humidity`, `state`, `power` |
| Alert rule | Generic: threshold + hysteresis on any numeric property; stale/offline; low battery | Greenhouse < 4 °C |
| Dashboard | Rendered from locations + device capabilities | Greenhouse vs outdoor card pair |

Working name: **zbui** (repo name). See open decision D9.

## 2. Components

```mermaid
flowchart LR
  subgraph Internet
    U[Phone / browser<br/>installed PWA]
    IdP[Third-party IdP<br/>Google / GitHub / Microsoft]
    PS[Browser push service<br/>FCM / APNs / Mozilla]
  end

  subgraph Host["Docker host (only the proxy publishes ports)"]
    P[Identity-aware proxy<br/>Pomerium · TLS · authn/authz]
    A[zbui app<br/>API · UI · ingest · alerts · push]
    DB[(SQLite<br/>./data)]
    M[Mosquitto<br/>authn + per-client ACL]
    Z[Zigbee2MQTT<br/>./z2m state]
    S[Simulator<br/>profile: dev]
  end

  C[[Coordinator USB<br/>e.g. ZBDongle-E]] -- serial --> Z
  Z -- "zigbee2mqtt/#" --> M
  S -. "same topics, dev only" .-> M
  M -- subscribe --> A
  A -- "…/set (operator role only)" --> M
  A --- DB
  U -- HTTPS 443 --> P
  P -- "OIDC" --> IdP
  P -- "HTTP + signed JWT" --> A
  P -- "admin users only, or LAN-only" --> Z
  A -- "RFC 8030/8291/8292" --> PS --> U
```

Docker networks: `mqtt` (mosquitto, z2m, app, simulator — internal, no egress needed except
z2m OTA if enabled) and `edge` (proxy, app, z2m frontend). MQTT is never published.

## 3. Data flow

1. **Ingest.** The app subscribes to `<base_topic>/#` (base topic configurable, default
   `zigbee2mqtt`). Handled topics, exactly as Zigbee2MQTT publishes them:
   - `<base>/bridge/devices` (retained) → device catalog: IEEE address, model, vendor,
     power source, and the `exposes` definitions (property name, type, unit, value range, access).
   - `<base>/bridge/state`, `<base>/bridge/info` → coordinator health, channel, version.
   - `<base>/<friendly_name>` → state payload (JSON object).
   - `<base>/<friendly_name>/availability` → `{"state":"online"|"offline"}` (requires
     availability enabled in Z2M; enabled in our template).
2. **Normalize.** For each state message: store the raw JSON once; for each key whose
   `exposes` entry is numeric or binary, write a typed row `(device, property, ts, value)`.
   Unknown keys stay in raw JSON and are still shown in the UI. **This is why new device types
   need no code changes**: the catalog tells us what a key means and its unit.
3. **Identity.** Devices are keyed by **IEEE address**, not friendly name, so a rename in Z2M
   doesn't orphan history. Friendly name is a mutable attribute.
4. **Evaluate.** Each new value runs through the rule engine (section 6).
5. **Serve.** REST API under `/api/v1`, SSE stream for live updates, static PWA.
6. **Control (later, designed now).** Writable exposes (`access` bit 2) can be set via
   `POST /api/v1/devices/{id}/commands` → `<base>/<name>/set`. Requires the `operator` role.

## 4. Configuration model

12-Factor: secrets and deployment values in `.env`; everything else in one commented
`config/zbui.yaml`. Both have committed `*.example` files; real ones are git-ignored.

```yaml
# config/zbui.example.yaml (sketch)
site:
  name: "My Garden"            # shown in UI title / notifications
  timezone: America/Chicago    # display only; storage and API are UTC
units: { temperature: celsius } # UI default; users can override per account

auth:
  mode: pomerium               # pomerium | oauth2-proxy | none-lan (see D4)
  users:                       # allowlist; everyone else is denied at proxy AND app
    - email: alice@example.com
      roles: [admin]           # admin ⊃ operator ⊃ viewer
    - email: bob@example.com
      roles: [viewer]

locations:
  - id: greenhouse
    name: Greenhouse
  - id: porch
    name: Porch (ambient)

devices:                       # optional overrides; undeclared devices still appear
  greenhouse_th: { location: greenhouse, label: "Greenhouse sensor" }
  outdoor_th:    { location: porch,      label: "Outdoor ambient" }
  greenhouse_plug: { location: greenhouse, label: "Heater outlet" }

alerts:
  defaults:
    stale_after: 30m           # no message in this long → stale
    battery_low: 20            # %
  rules:
    - name: Greenhouse too cold
      device: greenhouse_th
      property: temperature
      below: 4                 # SI units, always
      clear_above: 5           # hysteresis band
      for: 10m                 # must hold this long before firing
      repeat: 2h               # re-notify interval while active
```

The bootstrap script (`./zbui setup` or `make setup`) generates secrets, writes the Z2M and
Mosquitto configs from these values, renders Pomerium policy from `auth.users`, and validates
everything against a JSON Schema, failing fast with a line-numbered error.

## 5. Storage

- `devices` (IEEE, friendly name, model, exposes JSON, last_seen, availability)
- `messages` (device, ts, raw JSON) — retention configurable, default 30 days
- `readings` (device, property, ts, value REAL) — narrow table, indexed `(device, property, ts)`
- `readings_hourly` (min/max/avg/count) — rolled up continuously, kept indefinitely
- `alert_state`, `alert_events`, `users`, `push_subscriptions`, `user_prefs`

Volume check: a few sensors reporting every 1–5 min ≈ 10k rows/day. SQLite (WAL mode) handles
years of this on a Pi. Access is behind a repository layer so Postgres can be added later
without touching the rest of the app.

## 6. Alerting

Per (rule, device) state machine: `ok → pending (condition true, waiting out "for") → firing →
ok (only after crossing the clear threshold)`. That gives hysteresis and debounce.

- **Rule types:** threshold (any numeric property, `above`/`below` + clear bound), stale (no
  message within `stale_after`), offline (Z2M availability), battery low.
- **Rate limiting:** notify on transition to firing and on resolve; re-notify at most every
  `repeat`; global per-user cap (e.g. 10/hour) with a digest when exceeded.
- **Delivery:** Web Push to each opted-in user's subscriptions; per-user mute per rule or
  location. Push endpoints returning 404/410 are deleted.
- Alert state survives restarts (persisted), and a restart doesn't re-fire active alerts.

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

**Recommendation: Pomerium.** It matches the requirement that the app sees nothing
unauthenticated, gives a signed per-request assertion the app can verify cheaply, handles
TLS itself, and per-route policy covers the admin-only Z2M frontend in the same config.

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
| Manifest fetch | Browsers fetch the manifest **without credentials** by default, so it would get a login redirect and install would fail. Fix: serve `manifest.webmanifest` and icons on a public, unauthenticated Pomerium route (they contain nothing sensitive), or use `<link rel="manifest" crossorigin="use-credentials">`. Plan: public route, because iOS handling of `use-credentials` has been inconsistent. |
| Service worker script | Same-origin fetch with cookies. If the session has expired, the update check gets a redirect, which the SW spec treats as a failure. The installed SW keeps running; it updates after the next login. Harmless. |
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
| Cloudflare Access (replaces Pomerium) | Multiple IdPs free, signed `Cf-Access-Jwt-Assertion` JWT | Auth moved to a SaaS; same TLS-termination caveat. Could be a second `IdentityProvider` later |
| Tailscale Funnel | No inbound ports, TLS ends on your host | `*.ts.net` hostnames only, so no custom domain; bandwidth-limited |
| Tailscale (no Funnel) / VPN only | Not Internet-facing at all | Every device needs the client; harder for non-technical users |

**Recommendation:** direct 443 if you have a routable IP: fewest dependencies and true end-to-end
TLS. Document Cloudflare Tunnel as the supported alternative for CGNAT users. Z2M frontend is
never on the public route either way; default is a LAN-only bind, with an admin-only Pomerium
route as an option.

## 9. Security baseline (ASVS L2 as checklist)

- Only the proxy publishes ports. All other services on internal networks.
- Mosquitto: `allow_anonymous false`, password file generated by setup, ACLs:
  `zigbee2mqtt` rw `zigbee2mqtt/#`; `zbui` read `zigbee2mqtt/#`, write `zigbee2mqtt/+/set`
  only; `simulator` write `zigbee2mqtt/#` (dev profile only, and its account is not created in
  production setup).
- Containers: non-root, `read_only: true` root FS where the image allows, `cap_drop: [ALL]`,
  `no-new-privileges`. Coordinator passed with `devices:` only to z2m.
- Headers: HSTS (proxy), strict CSP (`default-src 'self'`; no inline scripts), `frame-ancestors
  'none'`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `X-Content-Type-Options`.
- Secrets in `.env` / `secrets/` (git-ignored), generated, never defaulted. Pre-commit secret
  scan (gitleaks) and CI scan.
- SBOM (CycloneDX via Syft) and image vulnerability scan (Trivy or Grype) in CI.

## 10. Standards map

| Area | Standard |
|---|---|
| API | REST, `/api/v1`, OpenAPI 3.1 served at `/api/v1/openapi.json`, RFC 9457 errors, RFC 3339 UTC timestamps, SI units, cursor pagination (`?limit=&cursor=`), filters as query params |
| Auth | OAuth 2.0 / OIDC (at proxy), JWT RFC 7519 + JWKS RFC 7517 |
| Push / PWA | RFC 8030, RFC 8291, RFC 8292; W3C Web App Manifest, Service Worker |
| Messaging | MQTT 3.1.1/5, Zigbee2MQTT conventions unchanged |
| Ops | 12-Factor, Compose Specification, OCI image labels, `/healthz` `/readyz`, JSON logs to stdout, optional Prometheus `/metrics` |
| Security | OWASP ASVS 5.0 L2, OWASP Secure Headers, SPDX license headers, CycloneDX SBOM |
| UI | WCAG 2.2 AA |
| Process | SemVer, Keep a Changelog, Conventional Commits, MADR ADRs, GitHub flow |

## 11. Repo layout (planned)

```
app/            backend (package, tests, Dockerfile)
web/            frontend source (built into app image)
simulator/      dev-only MQTT publisher
deploy/         compose.yaml, mosquitto/, zigbee2mqtt/, pomerium/ templates
config/         zbui.example.yaml, JSON Schema
scripts/ zbui   setup / up / down / logs / backup / restore / pair / sim on|off
docs/           architecture.md, adr/, hardware-day.md, idp/<provider>.md
```

## 12. Open decisions

Each has a default; "go" accepts all defaults.

| # | Decision | Default | Alternatives (one-line trade-off) |
|---|---|---|---|
| D1 | Backend language / framework | **Python 3.13 + FastAPI** (aiomqtt, pywebpush, PyJWT, SQLAlchemy Core). OpenAPI 3.1 generated natively; easiest for DIY contributors; Ruff + mypy | **Go**: single static multi-arch binary, lowest RAM on a Pi, more code for OpenAPI. **TypeScript/Node (Fastify)**: one language front and back |
| D2 | Frontend | **Svelte 5 + Vite SPA**, static build served by the app; `vite-plugin-pwa` (Workbox) for SW; **uPlot** for time-series charts (small, fast) | **htmx + server templates**: least JS, but weaker for offline/PWA and live charts. **React**: biggest ecosystem, heavier |
| D3 | Database | **SQLite (WAL)** with hourly rollups | **Postgres**: only if multiple app replicas or very many devices. **TimescaleDB**: not justified at this scale |
| D4 | Auth layer | **Pomerium**, one IdP (Google), self-hosted authenticate route | oauth2-proxy + Caddy (lighter, no signed assertion for GitHub); Cloudflare Access (multi-IdP, SaaS) |
| D5 | Exposure | **Direct 443/80 port forward + Pomerium autocert** | Cloudflare Tunnel (CGNAT, hides IP, TLS terminated at Cloudflare) |
| D6 | Z2M frontend access | **LAN-only bind** (`<host-lan-ip>:8080`), with an admin-only proxy route documented | Admin-only proxy route by default |
| D7 | Zigbee channel | **25** (least overlap with Wi-Fi 1/6/11 in most homes); 15 or 20 if your Wi-Fi survey says so. Some older devices dislike 25/26, none of the ordered ones | 15, 20 |
| D8 | License | **Apache-2.0**: permissive plus an explicit patent grant | **MIT**: shortest and most permissive, no patent clause. **AGPL-3.0**: anyone running a modified public instance must share source; deters some contributors and corporate use |
| D9 | Project name | **zbui** (current repo) | Rename now, before it shows up in image names, env var prefixes and docs |
| D10 | Device control in v1 | **Read-only UI in v1**, command API + `operator` role designed but behind a config flag | Enable plug on/off in v1 |
| D11 | Local dev TLS | **mkcert-style local CA** generated by setup, hostnames `zbui.localhost` / `auth.localhost` | Self-signed |
