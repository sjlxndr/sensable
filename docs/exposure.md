# Putting Sensable on the Internet

Pick one with `SENSABLE_TLS` (ADR-0006). The Zigbee2MQTT admin page is never on the public route
unless you explicitly enable `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE` (admin role only).

## Option A: port forwarding (`SENSABLE_TLS=acme`)

Needs a public IPv4 address (not CGNAT) or IPv6 reachability.

1. DNS: point `<domain>` and `auth.<domain>` (A/AAAA records) at your public IP. If your IP
   changes, use your registrar's or router's dynamic DNS.
2. Router: forward TCP **443** and **80** to the Sensable host. Port 80 serves only Let's Encrypt
   challenges and redirects to HTTPS. Where the host's 443 or 80 is taken, set `SENSABLE_HTTPS_PORT`
   or `SENSABLE_HTTP_PORT` in `.env` and forward the router's 443 or 80 to it; browsers still use
   443.
3. `.env`: `SENSABLE_TLS=acme`, `SENSABLE_DOMAIN=<domain>`, `SENSABLE_ACME_EMAIL=<you>`, then
   `./sensable up`. Pomerium gets and renews certificates itself (`data/pomerium/autocert`).

What's exposed: Pomerium only. With the default `pomerium` verifier, unauthenticated requests never
reach the app.

## Option B: Cloudflare Tunnel (`SENSABLE_TLS=tunnel`)

No open ports, works behind CGNAT, hides your home IP. The trade-off: Cloudflare terminates TLS
and can see the traffic. The domain must use Cloudflare DNS.

1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → create a tunnel (cloudflared type) and
   copy its **token**.
2. Add two public hostnames to the tunnel, both with service `http://pomerium:80`:
   `<domain>` and `auth.<domain>`. With `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE=true`, add `z2m.<domain>` the same
   way.
3. `.env`:
   ```bash
   SENSABLE_TLS=tunnel
   COMPOSE_PROFILES=zigbee,tunnel
   SENSABLE_CLOUDFLARE_TUNNEL_TOKEN=<token>
   SENSABLE_HTTPS_BIND=127.0.0.1
   SENSABLE_HTTP_BIND=127.0.0.1
   ```
4. `./sensable up`.

In this mode Pomerium speaks plain HTTP on the internal Docker network only, and the app sets HSTS
itself.

## Option C: behind a reverse proxy you already run (`SENSABLE_TLS=proxy`)

For a host where a reverse proxy container (nginx, Caddy, Traefik) already serves other sites on 80
and 443. The proxy terminates TLS for the Sensable names and forwards plain HTTP to Sensable's
Pomerium over a shared Docker network. Pomerium publishes no host port. Your proxy holds the
certificates and sees the traffic in plaintext, as Cloudflare does in option B. Behavior and threat
model: [docs/specs/proxy-tls.md](specs/proxy-tls.md).

Needs Docker Compose 2.24 or later. The proxy must run as a container and serve the Sensable names
on 443; a proxy installed directly on the host, or on another port, is not supported.

1. DNS: point `<domain>` and `auth.<domain>` at the host, as for the proxy's other sites (and
   `z2m.<domain>` if you turn on `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`).
2. Create the shared network once. It belongs to neither stack, so `./sensable down` leaves it
   alone:
   ```bash
   docker network create sensable-proxy
   ```
   To use another name, set `SENSABLE_PROXY_NETWORK` in `.env` and use that name below.
3. `.env`:
   ```bash
   SENSABLE_TLS=proxy
   SENSABLE_DOMAIN=<domain>
   COMPOSE_FILE=compose.yaml:compose.proxy.yaml
   ```
   `./sensable setup` refuses proxy mode without the overlay, which keeps Pomerium's plain-HTTP
   listener off the host's ports. `./sensable` takes `COMPOSE_FILE` from `.env` only. If the network
   is missing, `./sensable up` fails with `network sensable-proxy declared as external, but could
   not be found`, naming your network if you set `SENSABLE_PROXY_NETWORK`.
4. Attach your proxy's container to the network.

   First, if your proxy reaches an upstream of its own called `pomerium` (say, a Pomerium in the
   proxy's stack), rename that upstream. On `sensable-proxy`, Sensable's Pomerium answers to
   `sensable-pomerium` and also to `pomerium`, the name Compose gives every service, so a proxy that
   sends its own traffic to `pomerium` may reach Sensable's instead and those sites fail. Give the
   upstream a network alias in the proxy's compose file:
   ```yaml
   services:
     pomerium:
       networks:
         default:
           aliases: [proxy-pomerium]
   ```
   recreate that service (`docker compose up -d pomerium`), and point the proxy's config at the
   new name (`proxy_pass https://proxy-pomerium;`). Do all of this before the next part: the
   recreated proxy starts with whatever config is on disk.

   Then, in the proxy's own compose file:
   ```yaml
   services:
     nginx:
       networks: [default, sensable-proxy]
   networks:
     sensable-proxy:
       external: true
   ```
   and recreate it (`docker compose up -d nginx`).
5. Get certificates for `<domain>` and `auth.<domain>` (and `z2m.<domain>` with
   `SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`) the way your proxy gets its others. With certbot's webroot, the
   challenge arrives over plain HTTP, so add and load the port-80 server block below first, on its
   own: the 443 block names certificate files that don't exist yet, and `nginx -t` fails on it.
   Then, with `-w` the directory nginx serves as `root` for `/.well-known/acme-challenge/`:
   ```bash
   certbot certonly --webroot -w /var/www/certbot -d <domain> -d auth.<domain>
   ```
   and add the 443 block. To add `z2m.<domain>` to an existing certificate later, run the same
   command with `--expand` and every name, the old ones included.
6. `./sensable up`, then test the proxy's config and reload it (with nginx,
   `nginx -t && nginx -s reload`). A reload also picks up renewed certificates.

   If the proxy's config file is bind-mounted on its own (a single file, not a directory),
   overwrite it in place with `cp`. An editor or a tool that saves by replacing the file leaves the
   running container reading the old copy, and the reload changes nothing; recreate the container
   in that case.

nginx, with `<domain>` filled in. Pomerium is reached as `sensable-pomerium`, and the name is
resolved per request through Docker's DNS, so nginx and your other sites still start while Sensable
is down:

```nginx
# In the http block, once:
resolver 127.0.0.11 valid=10s ipv6=off;
map $http_upgrade $connection_upgrade { default upgrade; "" close; }

server {
  listen 80;
  server_name <domain> auth.<domain>;
  location /.well-known/acme-challenge/ { root /var/www/certbot; }
  location / { return 301 https://$host$request_uri; }
}

server {
  listen 443 ssl;
  server_name <domain> auth.<domain>;
  ssl_certificate     /etc/letsencrypt/live/<domain>/fullchain.pem;
  ssl_certificate_key /etc/letsencrypt/live/<domain>/privkey.pem;

  location / {
    set $sensable http://sensable-pomerium:80;
    proxy_pass $sensable;
    proxy_http_version 1.1;
    proxy_set_header Host $host;                    # Pomerium routes on the original name
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header Upgrade $http_upgrade;         # WebSockets (Zigbee2MQTT route)
    proxy_set_header Connection $connection_upgrade;
    proxy_buffering off;                            # live updates (Server-Sent Events)
    proxy_read_timeout 1h;
  }
}
```

Add `z2m.<domain>` to both `server_name` lines (and the certificate) if you turn on
`SENSABLE_ZIGBEE2MQTT_PROXY_ROUTE`. The same `location` block, with test certificates, runs in the local
suite as `tests/e2e/proxy.sh`.

Anything else on the shared network can reach Pomerium without TLS, so attach only the proxy.
With the default `pomerium` verifier, Pomerium still requires sign-in for every route except the
public PWA files and its own signing keys (`/.well-known/pomerium/jwks.json`).

## Another identity-aware proxy signs in (`SENSABLE_AUTH_VERIFIER=jwt-header`)

For an identity-aware proxy you already run, such as Cloudflare Access in front of option B's
tunnel. Your proxy signs people in and puts a signed token in a request header; the app checks
that token's signature, audience and expiry on every API request. Pomerium stays in front, in any
of the options above, but with every route public: it passes each request on to the app, and
refuses `/metrics`, which the app does not guard. It serves no Zigbee2MQTT frontend in this mode.

`.env`:

```bash
SENSABLE_AUTH_VERIFIER=jwt-header
SENSABLE_AUTH_JWKS_URL=https://<team>.cloudflareaccess.com/cdn-cgi/access/certs
SENSABLE_AUTH_AUDIENCE=<the audience your proxy puts in its tokens>
SENSABLE_AUTH_JWT_HEADER=Cf-Access-Jwt-Assertion
```

`SENSABLE_AUTH_JWT_HEADER` must name your proxy's header: Pomerium removes
`X-Pomerium-Jwt-Assertion` from every request it passes on, so setup refuses that name. Your proxy
must send the original `Host` (`<domain>`) to Pomerium.

What's exposed: whoever reaches Pomerium without going through your proxy gets the web app's files,
the health checks (`/healthz`, `/readyz`), the API's description and Pomerium's own endpoints, but
no data: every API request without a valid token is refused. Publish Pomerium only where your
proxy is the way in: with the tunnel, set both `SENSABLE_HTTPS_BIND` and `SENSABLE_HTTP_BIND` to
`127.0.0.1`, since Pomerium serves the tunnel on port 80; or use option C's network.
Behavior and threat model: [docs/specs/jwt-header-pomerium.md](specs/jwt-header-pomerium.md).

## Not on the Internet: lan-only (no sign-in)

`SENSABLE_AUTH_VERIFIER=lan-only` turns sign-in off. Pomerium still serves the app over HTTPS from
the local CA, with every route open, so **whoever can reach the address it is published on is the
admin**, and so is any container on the stack's `edge` network. Use it for the README's demo on
loopback, or on a home network where everyone on it may change everything.
[ADR-0033](adr/0033-lan-only-behind-a-sign-in-free-pomerium.md) records why.

Setup refuses lan-only unless all of these hold:

- `SENSABLE_TLS=local`;
- `SENSABLE_HTTPS_BIND` and `SENSABLE_HTTP_BIND` are set in `.env` to a loopback address
  (`127.0.0.1`) or a private address of this host (`192.168.1.10`), never left unset, which
  publishes on every address;
- `COMPOSE_PROFILES` holds neither `tunnel` nor `*`, and `COMPOSE_FILE` does not load
  `compose.proxy.yaml`.

What setup cannot check, and you must:

- Never forward the port from your router.
- Set those values in `.env`, not in your shell: Compose lets an exported `SENSABLE_HTTPS_BIND`,
  `SENSABLE_HTTP_BIND` or `COMPOSE_PROFILES` win over `.env`, and setup reads `.env` alone.
- Use Docker Engine 28.3.3 or later. Older engines let other machines on the same network segment
  reach a port published on `127.0.0.1` (moby/moby#45610), and 28.2.0 to 28.3.2 did so again after
  a firewalld reload (CVE-2025-54388).
- A Compose overlay of your own (`compose.override.yaml`, or a file in `COMPOSE_FILE`) can publish
  more; keep it from publishing the stack.

## Not supported: Tailscale Funnel

Funnel only serves `*.ts.net` names, not your own domain. Plain Tailscale (no Funnel) works fine for
private access: use `SENSABLE_TLS=local` or `acme` with a tailnet-resolvable name.
