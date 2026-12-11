<!-- SPDX-License-Identifier: Apache-2.0 -->
---
status: accepted
date: 2026-12-10
---

# lan-only behind a sign-in-free Pomerium, bounded by its bind address

Carries out [docs/specs/lan-only-stack.md](../specs/lan-only-stack.md). Amends
[ADR-0005](0005-auth-pomerium-pluggable-idp.md), which lists LAN-only among the app's verifiers.

## Context and Problem Statement

`LanOnlyVerifier` admits a request as the admin when its peer address is in a private network. In
the Compose stack the app's only peer is the ingress container, always on a Docker bridge inside
those networks, so the check passes for every caller. Under lan-only, setup also wrote no Pomerium
config: a fresh install had no entry point but the containers on the `edge` network, and an
earlier sign-in config kept serving, making each of its users the admin. Behind Docker's port
publishing the browser's own address cannot be recovered reliably either: a local connection
arrives from the Docker gateway.

## Considered Options

* A real stack mode: Pomerium with no sign-in in front, bounded by the address its ports are
  published on, which setup checks.
* Refuse lan-only in the stack and keep it for `sensable serve` on the host.
* Forward the client's address from the ingress and check it in the app.

## Decision Outcome

Chosen option: "a real stack mode", decided by the owner (2026-12-10). Setup renders a Pomerium
config whose routes are all public, keeping TLS from the local CA, and refuses lan-only unless
`SENSABLE_TLS=local`, both bind addresses are loopback or private, and neither the tunnel profile
nor the proxy overlay is in use. The bind address is the boundary, and the documentation says so.
Forwarding the address was rejected because Docker's port publishing hides it for local clients.
Refusing lan-only in the stack would leave the no-sign-in demo (#247) to build the same front end
later.

### Consequences

* Whoever reaches the bind address, and any container on `edge`, is the admin. `.env.example`,
  `SECURITY.md` and `docs/exposure.md` say so.
* `SENSABLE_AUTH_LAN_CIDRS` leaves `.env`; the app setting stays for `sensable serve`.
* Setup cannot see a router's port forward, a value exported in the shell, an operator's own
  Compose overlay, or a Docker Engine older than 28.3.3; the documentation names each.
