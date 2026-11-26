---
status: accepted
date: 2026-11-26
---

# Zigbee2MQTT frontend is LAN-only by default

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
* Opt-in route restricted to the `admin` role with a short session lifetime.
