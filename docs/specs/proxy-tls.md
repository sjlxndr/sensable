# Spec: running behind an existing reverse proxy (`ZBUI_TLS=proxy`)

Status: draft.

## Problem

zbui's exposure modes ([ADR-0006](../adr/0006-exposure-direct-or-cloudflare-tunnel.md)) assume
zbui's Pomerium owns ports 80 and 443 (`acme`) or that Cloudflare carries the traffic (`tunnel`).
A host that already serves other sites has a reverse proxy (nginx, Caddy, Traefik) on 80 and 443,
so `acme` collides with it and `tunnel` puts a third party in the path for no reason.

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

The operator creates the shared network once, before the first `./zbui up`:

```bash
docker network create zbui-proxy
```

and attaches their proxy's container to it. The network is external to both stacks, so
`./zbui down` and restarts of either stack leave it in place.

### What `zbui setup` renders

- Pomerium listens on plain HTTP, `address: ":80"` with `insecure_server: true`, no autocert and
  no certificates: the same listener as `tunnel`.
- `ZBUI_PUBLIC_URL` is `https://<ZBUI_DOMAIN>` with no port, whatever `ZBUI_HTTPS_PORT` says: the
  public port is the proxy's, and zbui publishes none.
- `ZBUI_AUTH_JWKS_URL` is `http://<ZBUI_DOMAIN>/.well-known/pomerium/jwks.json`, fetched inside
  Docker through the existing `edge` network alias; no `ZBUI_AUTH_JWKS_CA_FILE`.
- The closing line reads `setup ok: https://<domain> (tls=proxy, ...)`, without a port.
- Routes, policies and the authenticate URL (`https://<ZBUI_AUTH_DOMAIN>`) are unchanged.

### Validation

`zbui setup` fails with exit code 2 when `ZBUI_TLS=proxy` and `COMPOSE_FILE` in `.env` does not
list `compose.proxy.yaml` (entries split on `:`, matched by file name). Without the overlay,
Pomerium's plain-HTTP listener would be published on `0.0.0.0:80`.

`ZBUI_CLOUDFLARE_TUNNEL_TOKEN` is not required in this mode.

### `compose.proxy.yaml`

An overlay on `compose.yaml` that changes only the `pomerium` service:

- `ports: !reset []`: no host port is published, so the plain-HTTP listener is on no host
  interface.
- Joins the external network `${ZBUI_PROXY_NETWORK:-zbui-proxy}` with the alias `zbui-pomerium`,
  in addition to `edge`. The fixed alias avoids a clash with any other stack's service named
  `pomerium` on the proxy's other networks.

No other service joins the proxy network. `!reset` needs Docker Compose 2.24 or later, which
`docs/exposure.md` states for this mode.

### What the operator's proxy must do

Documented in [docs/exposure.md](../exposure.md), with an nginx example:

- Terminate TLS for `ZBUI_DOMAIN`, `ZBUI_AUTH_DOMAIN`, and `ZBUI_Z2M_DOMAIN` when
  `ZBUI_Z2M_PROXY_ROUTE` is on, and redirect HTTP to HTTPS for them.
- Forward to `http://zbui-pomerium:80` with the original `Host` header and
  `X-Forwarded-Proto: https`.
- Pass WebSocket upgrades (the Zigbee2MQTT route).
- Not buffer, and not time out, `/api/v1/events` (Server-Sent Events, keepalive every 15 s).

## Threat model

- **What crosses:** HTTP requests from the Internet, relayed by the operator's proxy as plain
  HTTP on the shared Docker network: `Host`, cookies, paths, bodies and `X-Forwarded-*`
  headers.
- **Who controls it:** anyone on the Internet controls the requests; the operator controls the
  proxy and every container on the shared network.
- **What must be refused:**
  1. Pomerium's plain-HTTP listener is not published on any host port in proxy mode.
  2. No zbui service other than Pomerium is reachable from the shared network, so a container
     there cannot reach the app, the broker or Zigbee2MQTT without passing Pomerium.
  3. `zbui setup` refuses proxy mode without the overlay (the case that would publish the
     listener on `0.0.0.0:80`).
  4. An unauthenticated request relayed by the proxy gets Pomerium's sign-in redirect, never
     app content.

CI already runs gitleaks and `npm audit`; it has no Python dependency audit. That is filed as
[#38](https://github.com/sjlxndr/zbui/issues/38) and does not block this change.

## Scope

### In scope (acceptance criteria)

1. `ZBUI_TLS=proxy` is accepted, and setup renders the Pomerium listener, `ZBUI_PUBLIC_URL`,
   JWKS URL and closing line described above.
2. Setup exits 2 with a message naming `compose.proxy.yaml` when the overlay is missing from
   `COMPOSE_FILE` (refusal 3).
3. `docker compose -f compose.yaml -f compose.proxy.yaml config` shows `pomerium` with no
   published ports (refusal 1) and `pomerium` as the only service on the proxy network
   (refusal 2).
4. On a running stack behind a test nginx terminating TLS, an unauthenticated request for
   `ZBUI_DOMAIN` gets a redirect to `ZBUI_AUTH_DOMAIN` (refusal 4), and a signed-in session
   loads the dashboard and its event stream.
5. `docs/exposure.md`, `.env.example`, the `compose.yaml` header, `docs/architecture.md` and
   ADR-0006 describe the mode.

### Out of scope

- Creating the shared network automatically, or editing the operator's proxy configuration.
- Client IP forwarding (PROXY protocol, trusted `X-Forwarded-For`).
- Any change to `acme`, `local` or `tunnel`, including how `tunnel` builds `ZBUI_PUBLIC_URL`.
- The outdated Google console menu names in `docs/idp/google.md`.

### Deferred

None yet.

### Assumptions

- A shared external Docker network rather than publishing Pomerium on a Docker bridge IP: it
  survives `./zbui down`, keeps the plain-HTTP listener off every host interface, and does not
  depend on how Docker's inter-bridge rules treat hairpinned traffic.
- The overlay is enabled with `COMPOSE_FILE` in `.env`, which Compose reads itself, so `./zbui`
  and a direct `docker compose` see the same stack and the CLI needs no new logic.
- The proxy network name is configurable (`ZBUI_PROXY_NETWORK`); the alias `zbui-pomerium` is
  fixed, since the operator's proxy config names it.
