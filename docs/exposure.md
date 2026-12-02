# Putting zbui on the Internet

Pick one with `ZBUI_TLS` (ADR-0006). The Zigbee2MQTT admin page is never on the public route
unless you explicitly enable `ZBUI_Z2M_PROXY_ROUTE` (admin role only).

## Option A: port forwarding (`ZBUI_TLS=acme`)

Needs a public IPv4 address (not CGNAT) or IPv6 reachability.

1. DNS: point `<domain>` and `auth.<domain>` (A/AAAA records) at your public IP. If your IP
   changes, use your registrar's or router's dynamic DNS.
2. Router: forward TCP **443** and **80** to the zbui host. Port 80 serves only Let's Encrypt
   challenges and redirects to HTTPS. Where the host's 443 or 80 is taken, set `ZBUI_HTTPS_PORT`
   or `ZBUI_HTTP_PORT` in `.env` and forward the router's 443 or 80 to it; browsers still use
   443.
3. `.env`: `ZBUI_TLS=acme`, `ZBUI_DOMAIN=<domain>`, `ZBUI_ACME_EMAIL=<you>`, then `./zbui up`.
   Pomerium gets and renews certificates itself (`data/pomerium/autocert`).

What's exposed: Pomerium only. Unauthenticated requests never reach the app.

## Option B: Cloudflare Tunnel (`ZBUI_TLS=tunnel`)

No open ports, works behind CGNAT, hides your home IP. The trade-off: Cloudflare terminates TLS
and can see the traffic. The domain must use Cloudflare DNS.

1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → create a tunnel (cloudflared type) and
   copy its **token**.
2. Add two public hostnames to the tunnel, both with service `http://pomerium:80`:
   `<domain>` and `auth.<domain>`. With `ZBUI_Z2M_PROXY_ROUTE=true`, add `z2m.<domain>` the same
   way.
3. `.env`:
   ```bash
   ZBUI_TLS=tunnel
   COMPOSE_PROFILES=zigbee,tunnel
   ZBUI_CLOUDFLARE_TUNNEL_TOKEN=<token>
   ZBUI_HTTPS_BIND=127.0.0.1
   ZBUI_HTTP_BIND=127.0.0.1
   ```
4. `./zbui up`.

In this mode Pomerium speaks plain HTTP on the internal Docker network only, and the app sets HSTS
itself.

## Option C: behind a reverse proxy you already run (`ZBUI_TLS=proxy`)

For a host where a reverse proxy container (nginx, Caddy, Traefik) already serves other sites on 80
and 443. The proxy terminates TLS for the zbui names and forwards plain HTTP to zbui's Pomerium over
a shared Docker network. Pomerium publishes no host port. Your proxy holds the certificates and sees
the traffic in plaintext, as Cloudflare does in option B. Behavior and threat model:
[docs/specs/proxy-tls.md](specs/proxy-tls.md).

Needs Docker Compose 2.24 or later. The proxy must run as a container and serve the zbui names on
443; a proxy installed directly on the host, or on another port, is not supported.

1. DNS: point `<domain>` and `auth.<domain>` at the host, as for the proxy's other sites (and
   `z2m.<domain>` if you turn on `ZBUI_Z2M_PROXY_ROUTE`).
2. Create the shared network once. It belongs to neither stack, so `./zbui down` leaves it alone:
   ```bash
   docker network create zbui-proxy
   ```
   To use another name, set `ZBUI_PROXY_NETWORK` in `.env` and use that name below.
3. `.env`:
   ```bash
   ZBUI_TLS=proxy
   ZBUI_DOMAIN=<domain>
   COMPOSE_FILE=compose.yaml:compose.proxy.yaml
   ```
   `./zbui setup` refuses proxy mode without the overlay, which keeps Pomerium's plain-HTTP
   listener off the host's ports. `./zbui` takes `COMPOSE_FILE` from `.env` only. If the network
   is missing, `./zbui up` fails with `network zbui-proxy declared as external, but could not be
   found`, naming your network if you set `ZBUI_PROXY_NETWORK`.
4. Attach your proxy's container to the network.

   First, if your proxy reaches an upstream of its own called `pomerium` (say, a Pomerium in the
   proxy's stack), rename that upstream. On `zbui-proxy`, zbui's Pomerium answers to
   `zbui-pomerium` and also to `pomerium`, the name Compose gives every service, so a proxy that
   sends its own traffic to `pomerium` may reach zbui's instead and those sites fail. Give the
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
       networks: [default, zbui-proxy]
   networks:
     zbui-proxy:
       external: true
   ```
   and recreate it (`docker compose up -d nginx`).
5. Get certificates for `<domain>` and `auth.<domain>` (and `z2m.<domain>` with
   `ZBUI_Z2M_PROXY_ROUTE`) the way your proxy gets its others. With certbot's webroot, the
   challenge arrives over plain HTTP, so add and load the port-80 server block below first, on its
   own: the 443 block names certificate files that don't exist yet, and `nginx -t` fails on it.
   Then, with `-w` the directory nginx serves as `root` for `/.well-known/acme-challenge/`:
   ```bash
   certbot certonly --webroot -w /var/www/certbot -d <domain> -d auth.<domain>
   ```
   and add the 443 block. To add `z2m.<domain>` to an existing certificate later, run the same
   command with `--expand` and every name, the old ones included.
6. `./zbui up`, then test the proxy's config and reload it (with nginx,
   `nginx -t && nginx -s reload`). A reload also picks up renewed certificates.

   If the proxy's config file is bind-mounted on its own (a single file, not a directory),
   overwrite it in place with `cp`. An editor or a tool that saves by replacing the file leaves the
   running container reading the old copy, and the reload changes nothing; recreate the container
   in that case.

nginx, with `<domain>` filled in. Pomerium is reached as `zbui-pomerium`, and the name is
resolved per request through Docker's DNS, so nginx and your other sites still start while zbui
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
    set $zbui http://zbui-pomerium:80;
    proxy_pass $zbui;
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
`ZBUI_Z2M_PROXY_ROUTE`. The same `location` block, with test certificates, runs in the local
suite as `tests/e2e/proxy.sh`.

Anything else on the shared network can reach Pomerium without TLS, so attach only the proxy.
Pomerium still requires sign-in for every route except the public PWA files and its own signing
keys (`/.well-known/pomerium/jwks.json`).

## Not supported: Tailscale Funnel

Funnel only serves `*.ts.net` names, not your own domain. Plain Tailscale (no Funnel) works fine for
private access: use `ZBUI_TLS=local` or `acme` with a tailnet-resolvable name.
