# Spec: `ZBUI_HTTPS_PORT` is a host port, and the public URL is always on 443

Status: draft.

**Audience:** whoever implements or reviews the fix for #82, and later whoever changes how
`./zbui setup` derives zbui's public URL (`build_plan` and `render_app` in
`app/src/zbui/setup.py`).

## Problem

`ZBUI_HTTPS_PORT` does two jobs today:

- `compose.yaml` publishes Pomerium's HTTPS listener on it
  (`${ZBUI_HTTPS_BIND:-0.0.0.0}:${ZBUI_HTTPS_PORT:-443}:443`).
- Outside `ZBUI_TLS=proxy`, setup also appends it to `ZBUI_PUBLIC_URL` when it is not 443
  (`render_app`), and to the URL in its closing `setup ok:` line.

Pomerium's config (`render_pomerium`) never carries the port: `authenticate_service_url` is
`https://<auth domain>` and each route's `from` is `https://<name>`. So with
`ZBUI_HTTPS_PORT=8443` and a browser on `https://<domain>:8443`, sign-in redirects to the
authenticate service on 443 and fails there (#82).

The port is also wrong in the public URL whenever the host port is not the port browsers use:

- Behind a router forwarding public 443 to host port 8443 (`ZBUI_TLS=acme`), browsers send
  `Origin: https://<domain>`, and `SecurityMiddleware` in `app/src/zbui/api/security.py` refuses
  every state-changing API request whose `Origin` is not `Settings.public_origin`, which then
  ends in `:8443`.
- With `ZBUI_TLS=tunnel`, Cloudflare serves the public names on 443 whatever the host publishes.

## Behavior

1. `ZBUI_HTTPS_PORT` and `ZBUI_HTTP_PORT` are the host ports Compose publishes Pomerium's
   listeners on, and nothing else. Setup does not read `ZBUI_HTTPS_PORT`.
2. In every TLS mode, setup writes `ZBUI_PUBLIC_URL=https://<ZBUI_DOMAIN>` with no port, and its
   closing line is `setup ok: https://<ZBUI_DOMAIN> (tls=...`. Proxy mode already behaves this
   way ([proxy-tls.md](proxy-tls.md)); the other modes now match it.
3. Browsers reach zbui on 443. Where the host's 443 is taken, something in front serves the
   public names on 443 and forwards to the host port: a router's port forward (`acme`), the
   tunnel (`tunnel`), or the operator's proxy (`proxy`). `.env.example` and
   [exposure.md](../exposure.md) say so.

## Scope

### In scope

- `build_plan` stops reading `ZBUI_HTTPS_PORT`; `Plan.https_port` goes, with the port suffix in
  `render_app` and in `run`'s closing line.
- The `.env.example` comment on the host ports, and a sentence in exposure.md's Option A.

Acceptance criteria:

1. With `ZBUI_TLS=local` and `ZBUI_HTTPS_PORT=8443`, setup writes
   `ZBUI_PUBLIC_URL=https://zbui.localhost` to `data/app.env`, and prints
   `setup ok: https://zbui.localhost (tls=local,`.
2. The same holds with `ZBUI_TLS=tunnel`.
3. Proxy mode's existing test (`test_proxy_mode_serves_plain_http_on_the_public_https_url`, with
   `ZBUI_HTTPS_PORT=18443`) still passes unchanged.

### Out of scope

- Serving zbui to browsers on a port other than 443. It would need the port in Pomerium's
  authenticate URL, in every route's `from`, and in the redirect URI registered with the IdP, and
  it is not supported.
- `render_pomerium`: its URLs already carry no port.
- `compose.yaml`: its use of `ZBUI_HTTPS_PORT` and `ZBUI_HTTP_PORT` is the host-port behavior
  above.

### Deferred

None.

### Assumptions

- An install that set `ZBUI_HTTPS_PORT` to something other than 443 outside proxy mode gets a
  `ZBUI_PUBLIC_URL` without the port at its next `./zbui setup`. Nothing that works today stops
  working: browsing to `https://<domain>:<port>` already fails at sign-in.
- The owner chose this over rendering the port into Pomerium's config (decided 2026-12-02).
