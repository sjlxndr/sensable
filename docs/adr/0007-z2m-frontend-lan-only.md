---
status: accepted
date: 2026-11-26
---

# Zigbee2MQTT frontend is LAN-only by default

Amended by [ADR-0015](0015-pairing-from-the-zbui-ui.md): pairing and device removal are also available in the zbui UI.

Amended by [ADR-0022](0022-device-administration-from-the-zbui-ui.md): re-interview and reconfigure are also available in the zbui UI.

Amended by [ADR-0031](0031-firmware-updates-as-a-transport-capability.md): OTA firmware updates are also available in the Sensable UI, behind a flag, off by default.

## Context and Problem Statement

The Zigbee2MQTT frontend can permit-join, remove devices, push OTA firmware and read the network key. Its own auth is a static token.

## Considered Options

* LAN-only bind
* Admin-only proxy route
* Both

## Decision Outcome

Chosen option: "LAN-only bind by default; admin-only Pomerium route opt-in". Admin work is rare and usually needs physical presence for pairing; exposing full network control remotely isn't worth the risk by default.

### Consequences

* Published only on the host's LAN IP.
* Opt-in route (`ZBUI_Z2M_PROXY_ROUTE=true`, hostname `z2m.<domain>`) restricted to the `admin` role.
* Pomerium's session lifetime is global, not per route, so the opt-in route shares `ZBUI_SESSION_LIFETIME`. Shorten that if you enable the route. The Z2M frontend's own `auth_token` stays on as a second factor.
