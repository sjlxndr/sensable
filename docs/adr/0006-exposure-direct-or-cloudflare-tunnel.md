---
status: accepted
date: 2026-11-26
---

# Exposure: direct port forward, Cloudflare Tunnel or an existing reverse proxy, chosen at setup

## Context and Problem Statement

Users' networks differ: some have a public IP, others are behind CGNAT. A custom domain is required.

## Considered Options

* Direct 443/80 port forward
* Cloudflare Tunnel
* Behind the host's existing reverse proxy
* Tailscale Funnel
* VPN only

## Decision Outcome

Chosen option: "Support both direct port forward and Cloudflare Tunnel; setup asks which", with a third path, behind an existing reverse proxy, added by the amendment below. Direct forward gives end-to-end TLS with no third party in the data path. Cloudflare Tunnel works behind CGNAT and hides the home IP. Tailscale Funnel is excluded because it does not support custom domains.

### Consequences

* Direct: Pomerium autocert (Let's Encrypt HTTP-01/TLS-ALPN-01), DDNS documented.
* Tunnel: `cloudflared` container in its own compose profile; Cloudflare terminates TLS (documented).
* Each path is documented. The existing-proxy path has an end-to-end run (`tests/e2e/proxy.sh`);
  the direct and tunnel paths do not, though the stack behind them is tested end to end with
  `ZBUI_TLS=local`.

## Amendment 2026-11-28: behind an existing reverse proxy

A host that already serves other sites has a reverse proxy on 80 and 443, which direct forwarding
collides with. `ZBUI_TLS=proxy` adds a third path: the operator's proxy terminates TLS and forwards
plain HTTP to Pomerium over a shared external Docker network, and Pomerium publishes no host port.
Pomerium still authenticates every route that is not public in the other modes. Behavior and
threat model: [docs/specs/proxy-tls.md](../specs/proxy-tls.md).

* Proxy: `compose.proxy.yaml` overlay, enabled with `COMPOSE_FILE`; the operator's proxy holds the
  certificates and sees plaintext, as Cloudflare does in tunnel mode.
