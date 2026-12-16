# Spec: `ZBUI_HTTPS_PORT` is a host port, and the public URL is always on 443

Status: implemented (PR #120).

Amended by [lan-only-stack.md](lan-only-stack.md): under lan-only, setup now renders a Pomerium
config with public routes to the ingress, and refuses lan-only unless TLS is `local` and both bind
addresses are loopback or private.

Amended by [jwt-header-pomerium.md](jwt-header-pomerium.md): under `jwt-header`, setup now renders
a Pomerium config with public routes to the ingress and refuses `/metrics`, so the operator's proxy
sits in front of Pomerium rather than in front of the app.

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
  every state-changing API request that carries an `Origin` other than `Settings.public_origin`,
  which then ends in `:8443`.
- With `ZBUI_TLS=tunnel`, Cloudflare serves the public names on 443 whatever the host publishes.

## Behavior

1. `ZBUI_HTTPS_PORT` and `ZBUI_HTTP_PORT` are the host ports Compose publishes Pomerium's
   listeners on, and nothing else. Setup does not read `ZBUI_HTTPS_PORT`.
2. In every TLS mode, setup writes `ZBUI_PUBLIC_URL=https://<ZBUI_DOMAIN>` with no port, and its
   closing line is `setup ok: https://<ZBUI_DOMAIN> (tls=...`. Proxy mode already behaves this
   way ([proxy-tls.md](proxy-tls.md)); the other modes now match it.
3. Browsers reach zbui on 443. With `acme`, a router forwards the public 443 to the host port,
   so `ZBUI_HTTPS_PORT` can differ from 443 where the host's 443 is taken. `tunnel` and `proxy`
   reach Pomerium over a Docker network and do not use the host ports for browser traffic.
4. Browsing to the host port directly (`https://<domain>:8443`) is not supported in any mode. It
   fails at sign-in today, and still does. On a host whose 443 is taken, `make e2e` still runs
   the end-to-end tests, since its browser runs inside the stack's Docker network (AGENTS.md,
   "Which checks prove a change"); a usable instance there runs in proxy mode behind the host's
   proxy.
5. `.env.example` replaces "For local testing where 443 is taken, e.g. 8443." on its host-port
   comment with what the ports are for and where browsers go:

   ```text
   # Host ports Pomerium is published on (not used with ZBUI_TLS=proxy). Browsers always use 443:
   # with acme, where the host's 443 is taken, have the router forward the public 443 here.
   ```

6. [exposure.md](../exposure.md), Option A, step 2 adds: where the host's 443 or 80 is taken,
   set `ZBUI_HTTPS_PORT` or `ZBUI_HTTP_PORT` in `.env` and forward the router's 443 or 80 to it.

## Scope

### In scope

- `build_plan` stops reading `ZBUI_HTTPS_PORT`; `Plan.https_port` goes, with the port suffix in
  `render_app` and in `run`'s closing line. `ZBUI_VAPID_SUBJECT`, which falls back to the same
  URL, follows it.
- The `.env.example` comment (item 5) and the exposure.md sentence (item 6).
- Tests in `app/tests/test_setup.py`, and a CHANGELOG line under Unreleased, Fixed.

Acceptance criteria, each a test in `app/tests/test_setup.py` that fails before the code change
unless it says otherwise:

1. With `ZBUI_HTTPS_PORT=8443`, setup writes `ZBUI_PUBLIC_URL=https://<domain>` to
   `data/app.env`, with `ZBUI_VAPID_SUBJECT` the same URL when `ZBUI_ACME_EMAIL` is empty, and
   prints `setup ok: https://<domain> (tls=<mode>,`, for each of
   `ZBUI_TLS=local`, `acme` and `tunnel` (with the `.env` each mode requires, such as
   `ZBUI_CLOUDFLARE_TUNNEL_TOKEN` for `tunnel` and a public domain for `acme`).
2. Proxy mode's existing test (`test_proxy_mode_serves_plain_http_on_the_public_https_url`, with
   `ZBUI_HTTPS_PORT=18443`) still passes unchanged. It passes before the change too: it guards
   the mode that already behaves this way.
3. `.env.example` holds the comment in item 5, and exposure.md the sentence in item 6, checked
   by reading them; no test.

### Out of scope

- Serving zbui to browsers on a port other than 443. It would need the port in Pomerium's
  authenticate URL, in every route's `from`, and in the redirect URI registered with the IdP, and
  it is not supported.
- `render_pomerium`: its URLs already carry no port, and `http_redirect_addr` stays `:80`.
- `compose.yaml`: its use of `ZBUI_HTTPS_PORT` and `ZBUI_HTTP_PORT` is the host-port behavior
  above.

### Deferred

None.

### Assumptions

- An install that set `ZBUI_HTTPS_PORT` to something other than 443 outside proxy mode gets a
  `ZBUI_PUBLIC_URL` without the port at its next `./zbui setup`. Nothing documented that works
  today stops working. With `ZBUI_AUTH_VERIFIER=pomerium`, the default and the only verifier setup
  renders Pomerium's routes for, browsers reach the app only through Pomerium, the one service
  publishing a port for the app's browsers (the app publishes none). A browser on
  `https://<domain>:<port>` already fails at sign-in there, since Pomerium sends it to the
  authenticate service on 443, and without a session it reaches no API route: the unauthenticated
  routes are the manifest, the icons and the favicon. `SecurityMiddleware` would now also refuse
  that browser's writes, since its `Origin` carries the port, but only after the sign-in that
  already fails. A browser coming through a forward of public 443 sends no port, and its writes
  are accepted for the first time.
- With `ZBUI_AUTH_VERIFIER=jwt-header` or `lan-only`, setup renders no Pomerium routes, and in an
  install that `./zbui setup` configures, the proxy in front of the app is the operator's own.
  Nothing in the tree documents one serving browsers on a port other than 443; one that did, with
  `ZBUI_HTTPS_PORT` set to match, now has its writes refused, and is left unsupported like any
  other non-443 public port.
- The owner chose this over rendering the port into Pomerium's config (decided 2026-12-02).
