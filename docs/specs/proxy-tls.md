# Spec: running behind an existing reverse proxy (`ZBUI_TLS=proxy`)

Status: implemented (PR #39).

## Problem

zbui's exposure modes ([ADR-0006](../adr/0006-exposure-direct-or-cloudflare-tunnel.md)) assume
zbui's Pomerium owns ports 80 and 443 (`acme`) or that Cloudflare carries the traffic (`tunnel`).
A host that already serves other sites has a reverse proxy on 80 and 443, so `acme` collides with
it and `tunnel` puts a third party in the path for no reason.

Requirement as stated by the owner: serve zbui under its own hostname on a host where an nginx
container already serves another site on 80 and 443, by fronting zbui with that nginx.

## Behavior

### Configuration

```bash
ZBUI_TLS=proxy
ZBUI_DOMAIN=zbui.example.org              # default auth name: auth.zbui.example.org
COMPOSE_FILE=compose.yaml:compose.proxy.yaml
# ZBUI_PROXY_NETWORK=zbui-proxy           # default
```

The operator creates the shared network once, before the first `./zbui up`, and attaches their
proxy's container to it:

```bash
docker network create zbui-proxy
```

The network is external to both stacks: `./zbui down` and restarts of either stack leave it in
place. If it does not exist, `./zbui check` still passes (Compose does not resolve external
networks for `config`), and `./zbui up` fails with Compose's own
`network zbui-proxy declared as external, but could not be found`.

The mode needs Docker Compose 2.24 or later (for `!reset`).

### `./zbui` reads `COMPOSE_FILE` from `.env` only

`./zbui` unsets any `COMPOSE_FILE` inherited from the shell before calling Compose, so the files
Compose loads are the ones `.env` names, which are the ones `zbui setup` validated. A direct
`docker compose -f ...` bypasses this, as it bypasses every other check the wrapper makes; the
`compose.yaml` header already says to use `./zbui`.

### What `zbui setup` renders

- Pomerium listens on plain HTTP, `address: ":80"` with `insecure_server: true`, no autocert and
  no certificates: the same listener as `tunnel`.
- `ZBUI_PUBLIC_URL` is `https://<ZBUI_DOMAIN>` with no port, whatever `ZBUI_HTTPS_PORT` says.
  The proxy must serve the zbui names on 443: the app compares the browser's `Origin` with this
  URL on every state-changing request.
- `ZBUI_AUTH_JWKS_URL` is `http://<ZBUI_DOMAIN>/.well-known/pomerium/jwks.json`, fetched inside
  Docker through the existing `edge` network alias; no `ZBUI_AUTH_JWKS_CA_FILE`.
  [hardening-items.md](hardening-items.md) later moved it to
  `http://pomerium/.well-known/pomerium/jwks.json`, the service's own name.
- The closing line reads `setup ok: https://<domain> (tls=proxy, ...)`, without a port.
- Routes, policies and the authenticate URL (`https://<ZBUI_AUTH_DOMAIN>`) are unchanged.

### Validation

`zbui setup` fails with exit code 2 when `ZBUI_TLS=proxy` and `COMPOSE_FILE` in `.env` does not
list `compose.proxy.yaml` (entries split on `:`, matched by file name). Without the overlay,
Compose would publish Pomerium's plain-HTTP listener on `0.0.0.0:80`.

`ZBUI_CLOUDFLARE_TUNNEL_TOKEN` is not required in this mode.

### `compose.proxy.yaml`

An overlay on `compose.yaml` that changes only the `pomerium` service and declares one network:

```yaml
services:
  pomerium:
    ports: !reset []
    networks:
      proxy:
        aliases: [zbui-pomerium]
networks:
  proxy:
    external: true
    name: ${ZBUI_PROXY_NETWORK:-zbui-proxy}
```

- No host port is published, so the plain-HTTP listener is on no host interface.
- Pomerium keeps its `edge` network and aliases from `compose.yaml`.
- On the proxy network Pomerium also answers to `pomerium` and to its container name: Compose
  registers the service name on every network and has no option to drop it. A proxy whose own
  upstream is called `pomerium` must rename that upstream (see below). The documented name is
  `zbui-pomerium`. Two zbui stacks behind one proxy use separate networks.

No other service joins the proxy network.

### What the operator's proxy must do

Documented in [docs/exposure.md](../exposure.md), with an nginx example:

- Run as a container on the shared network.
- Terminate TLS on 443 for `ZBUI_DOMAIN`, `ZBUI_AUTH_DOMAIN`, and `ZBUI_Z2M_DOMAIN` when
  `ZBUI_Z2M_PROXY_ROUTE` is on, and redirect HTTP to HTTPS for them.
- Forward to `http://zbui-pomerium:80` with the original `Host` header and
  `X-Forwarded-Proto: https`.
- Not use `pomerium` as the name of any other upstream: on the shared network that name is
  zbui's Pomerium.
- Resolve `zbui-pomerium` at request time, not at startup (nginx: `resolver 127.0.0.11` and a
  variable in `proxy_pass`), so the proxy and its other sites start while the zbui stack is down.
- Pass WebSocket upgrades (the Zigbee2MQTT route).
- Not buffer, and not time out, `/api/v1/events` (Server-Sent Events, keepalive every 15 s).

## Threat model

- **What crosses:**
  - HTTP requests from the Internet, relayed by the operator's proxy as plain HTTP on the shared
    network: `Host`, cookies, paths, bodies and `X-Forwarded-*` headers.
  - Requests from any other container on the shared network straight to `zbui-pomerium:80`,
    bypassing the proxy's TLS and any limits it applies, with any `Host` and headers.
  - The sign-in round trip (redirect to the IdP, callback to `ZBUI_AUTH_DOMAIN`). This travels
    the same path as in the other modes, and Pomerium handles it unchanged.
- **Who controls it:** anyone on the Internet controls the requests. The operator controls the
  proxy and decides which containers join the shared network; every one of them is inside the
  set of clients that can reach Pomerium without TLS.
- **What must be refused:**
  1. Pomerium's plain-HTTP listener is not published on any host port in proxy mode.
  2. No zbui service other than Pomerium is reachable from the shared network, so a container
     there cannot reach the app, the broker or Zigbee2MQTT without passing Pomerium.
  3. `zbui setup` refuses proxy mode without the overlay, and `./zbui` ignores a shell
     `COMPOSE_FILE` that would drop it.
  4. An unauthenticated request for an authenticated route, relayed by the proxy, gets
     Pomerium's sign-in redirect. The public routes (`/manifest.webmanifest`, `/icons/`,
     `/favicon.ico`, Pomerium's JWKS) stay public, as in the other modes.
  5. A request on the shared network whose `Host` matches no route gets no app content.

CI already runs gitleaks and `npm audit`; it has no Python dependency audit. That is filed as
[#38](https://github.com/sjlxndr/zbui/issues/38) and does not block this change.

## Scope

### In scope (acceptance criteria)

1. `ZBUI_TLS=proxy` is accepted, and setup renders the Pomerium listener, `ZBUI_PUBLIC_URL`,
   JWKS URL and closing line described above, ignoring `ZBUI_HTTPS_PORT` (unit tests in
   `app/tests/test_setup.py`).
2. Setup exits 2 with a message naming `compose.proxy.yaml` when the overlay is missing from
   `COMPOSE_FILE` (refusal 3; unit test).
3. With a shell `COMPOSE_FILE=compose.yaml` exported, `./zbui` still loads the overlay
   (refusal 3), and `docker compose -f compose.yaml -f compose.proxy.yaml config` shows
   `pomerium` with no published ports (refusal 1) and as the only service on the proxy network
   (refusal 2). The proxy e2e run below checks all three before it starts its probes.
4. A proxy e2e run, `tests/e2e/proxy.sh` (`make e2e-proxy`, and a step in CI's `e2e` job), on a
   throwaway copy of the repo like `tests/e2e/run.sh`:
   - stack in proxy mode with the simulator and the TEST-ONLY mock IdP, on a uniquely named
     proxy network that the run creates and removes;
   - a test nginx on that network only, terminating TLS with a certificate from the local CA
     (`render_local_ca`, called by the harness), configured with request-time resolution;
   - the mock IdP joined to that network as well, with its host port reset, so the run
     publishes no host port at all;
   - a checker container on that network only, which asserts:
     - unauthenticated `GET /api/v1/devices` gets a redirect whose `Location` is `https://` on
       `ZBUI_AUTH_DOMAIN` (refusal 4);
     - `/manifest.webmanifest` and `/favicon.ico` return 200 without a session (refusal 4's
       public routes);
     - after the mock IdP sign-in, the session cookie is `Secure`, `GET /api/v1/devices` returns
       JSON, `/api/v1/events` streams, and `PUT /api/v1/me/preferences` with the zbui `Origin`
       and `X-Requested-With: zbui` succeeds (the CSRF check accepts the public URL);
     - a request straight to `zbui-pomerium:80` with `Host: zbui-pomerium` gets no app content
       (refusal 5);
     - nginx starts while the zbui stack is stopped.
5. `docs/exposure.md` (including the Compose 2.24 requirement and the nginx example),
   `.env.example`, the `compose.yaml` header, `docs/architecture.md` (section 8's table and its
   "both are supported and tested" decision, and the D5 row),
   `docs/local-tls.md`, `README.md`, `AGENTS.md` (layout and checks tables), `CHANGELOG.md` and
   ADR-0006 describe the mode.

### Out of scope

- Creating the shared network automatically, or editing the operator's proxy configuration.
- A proxy running on the host rather than as a container, and a proxy serving zbui on a port
  other than 443.
- Client IP forwarding (PROXY protocol, trusted `X-Forwarded-For`).
- Any change to `acme`, `local` or `tunnel`, including how `tunnel` builds `ZBUI_PUBLIC_URL`.
- The outdated Google console menu names in `docs/idp/google.md`.

### Deferred

None yet.

### Assumptions

- A shared external Docker network rather than publishing Pomerium on a Docker bridge IP: it
  survives `./zbui down`, keeps the plain-HTTP listener off every host interface, and does not
  depend on how Docker's inter-bridge rules treat hairpinned traffic.
- The overlay is enabled with `COMPOSE_FILE` in `.env`, which Compose reads itself; `./zbui`
  clears the shell's copy so `.env` decides.
- The proxy network name is configurable (`ZBUI_PROXY_NETWORK`); the alias `zbui-pomerium` is
  fixed, since the operator's proxy config names it.
- The `pomerium` name clash is documented rather than avoided with a relay container that would
  be the only thing on the shared network: a clash shows at once (requests for the proxy's own
  site reach zbui's Pomerium, which has no route for them and answers 404), and the relay is an
  extra container to harden and keep current. Checked with Compose 2.40.3: a service attached to
  an external network with an explicit alias still gets its service name as a DNS name there.
- Pomerium on `insecure_server` matches `https://` routes by `Host` behind a TLS-terminating
  proxy, as it does behind Cloudflare in `tunnel` mode. Nothing in the repo tests that today;
  criterion 4 does.
- `X-Forwarded-Proto: https` is required of the proxy because it is what every proxy in front of
  Pomerium sends; criterion 4's `https` redirect and `Secure` cookie do not depend on it
  (`authenticate_service_url` is fixed to `https`). Checked once by hand with Pomerium
  v0.34.2: with the header removed from the test nginx, every criterion 4 check still passes.
- `./zbui` clearing a shell `COMPOSE_FILE` applies in every mode, not only `proxy`.
- The proxy e2e run checks with curl in a container rather than Playwright, reaching the zbui
  names through the test nginx with `--connect-to`. It publishes no host port, so it runs on a
  host whose 443 is taken, and the test nginx carries no zbui aliases that Pomerium could
  resolve to.
- The proxy e2e run copies the throwaway-repo steps of `tests/e2e/run.sh` rather than sharing
  them, so `run.sh`, which needs host port 443, is left unchanged.
