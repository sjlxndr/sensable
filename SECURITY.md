# Security policy

## Reporting a vulnerability

Please **do not open a public issue**. Use GitHub's
[private vulnerability reporting](https://github.com/sjlxndr/sensable/security/advisories/new) for
this repository. You'll get an acknowledgement within 7 days and a fix or mitigation plan within
30 days for confirmed issues.

## Supported versions

Only the latest release receives security fixes until 1.0.

## Scope and design

Sensable is designed to be exposed to the Internet behind its identity-aware proxy. Relevant reports
include, among others:
- authentication or allowlist bypass, including forged or replayed identity assertions;
- CSRF, XSS or CSP bypass in the web UI;
- MQTT ACL bypass between services;
- secrets written somewhere other than `secrets/` and `data/`, or with weak permissions.

The review checklist is OWASP ASVS 5.0 Level 2. Security-relevant decisions are recorded in
`docs/adr/` and summarized in `docs/architecture.md` §7 and §9.

Out of scope: the test-only mock IdP in `tests/e2e/` (never deployed), and lan-only mode's lack of
sign-in: by design, whoever can reach the address it is published on is the admin
([docs/exposure.md](docs/exposure.md)). A way to run lan-only on an address or in a mode that setup
should refuse is in scope.
