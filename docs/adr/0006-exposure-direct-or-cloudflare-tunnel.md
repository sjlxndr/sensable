---
status: accepted
date: 2026-11-26
---

# Exposure: direct port forward or Cloudflare Tunnel, chosen at setup

## Context and Problem Statement

Users' networks differ: some have a public IP, others are behind CGNAT. A custom domain is required.

## Considered Options

* Direct 443/80 port forward
* Cloudflare Tunnel
* Tailscale Funnel
* VPN only

## Decision Outcome

Chosen option: "Support both direct port forward and Cloudflare Tunnel; setup asks which". Direct forward gives end-to-end TLS with no third party in the data path. Cloudflare Tunnel works behind CGNAT and hides the home IP. Tailscale Funnel is excluded because it does not support custom domains.

### Consequences

* Direct: Pomerium autocert (Let's Encrypt HTTP-01/TLS-ALPN-01), DDNS documented.
* Tunnel: `cloudflared` container in its own compose profile; Cloudflare terminates TLS (documented).
* Both paths are documented and tested.
