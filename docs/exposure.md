# Putting zbui on the Internet

Pick one with `ZBUI_TLS` (ADR-0006). The Zigbee2MQTT admin page is never on the public route
unless you explicitly enable `ZBUI_Z2M_PROXY_ROUTE` (admin role only).

## Option A: port forwarding (`ZBUI_TLS=acme`)

Needs a public IPv4 address (not CGNAT) or IPv6 reachability.

1. DNS: point `<domain>` and `auth.<domain>` (A/AAAA records) at your public IP. If your IP
   changes, use your registrar's or router's dynamic DNS.
2. Router: forward TCP **443** and **80** to the zbui host. Port 80 serves only Let's Encrypt
   challenges and redirects to HTTPS.
3. `.env`: `ZBUI_TLS=acme`, `ZBUI_DOMAIN=<domain>`, `ZBUI_ACME_EMAIL=<you>`, then `./zbui up`.
   Pomerium gets and renews certificates itself (`data/pomerium/autocert`).

What's exposed: Pomerium only. Unauthenticated requests never reach the app.

## Option B: Cloudflare Tunnel (`ZBUI_TLS=tunnel`)

No open ports, works behind CGNAT, hides your home IP. The trade-off: Cloudflare terminates TLS
and can see the traffic. The domain must use Cloudflare DNS.

1. Cloudflare dashboard → Zero Trust → Networks → Tunnels → create a tunnel (cloudflared type) and
   copy its **token**.
2. Add two public hostnames to the tunnel, both with service `http://pomerium:80`:
   `<domain>` and `auth.<domain>`.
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

## Not supported: Tailscale Funnel

Funnel only serves `*.ts.net` names, not your own domain. Plain Tailscale (no Funnel) works fine for
private access: use `ZBUI_TLS=local` or `acme` with a tailnet-resolvable name.
