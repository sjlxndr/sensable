---
status: accepted
date: 2026-11-26
---

# Auth: Pomerium with pluggable IdP and app-side identity verifier

## Context and Problem Statement

The UI is Internet-facing. Users authenticate with third-party IdPs (Google for the first deployment; Keycloak, Authentik, Okta, Entra etc. for others) and must be on a config allowlist. Unauthenticated traffic must not reach the app.

## Considered Options

* Pomerium
* oauth2-proxy + Caddy
* Cloudflare Access
* OIDC in the app

## Decision Outcome

Chosen option: "Pomerium as default proxy; IdP chosen by config; app verifies identity through an `IdentityVerifier` interface". Pomerium supports the major IdPs natively and any generic OIDC issuer, issues a signed per-request JWT the app verifies via JWKS, handles ACME TLS, and has per-route policy.

### Consequences

* IdP is a config block (provider, issuer, client id/secret) with a doc page per provider; setup validates it.
* One IdP per Pomerium instance; multiple logins are done by pointing Pomerium at a federating broker (Keycloak, Authentik, Auth0), documented.
* Self-hosted authenticate route is configured (`authenticate_service_url`), needing a second hostname.
* App verifiers in v1: Pomerium JWT, generic signed-JWT header + JWKS (Cloudflare Access, oauth2-proxy ID token), LAN-only.
* The app re-checks the allowlist on every request (defense in depth).
