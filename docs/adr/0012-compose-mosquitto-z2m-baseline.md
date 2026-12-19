---
status: accepted
date: 2026-11-26
---

# Runtime baseline: Docker Compose, Mosquitto with per-client ACLs, Zigbee2MQTT

Amended by [ADR-0029](0029-radios-as-transport-plug-ins.md): the app needs Zigbee2MQTT only when
its transport is enabled.
Amended by [ADR-0036](0036-mqtt-on-the-network-for-generic-gateways.md): the owner may publish
Mosquitto's listener on the network for generic gateways.

## Context and Problem Statement

Decisions made in the original handoff, recorded here.

## Considered Options

* Docker Compose
* Kubernetes
* Bare metal

## Decision Outcome

Chosen option: "Docker Compose with pinned, multi-arch images". Boring, well understood, fits a single home server or Pi.

### Consequences

* Services: `eclipse-mosquitto:2`, `koenkk/zigbee2mqtt`, zbui app, Pomerium; simulator in the `dev` profile.
* Coordinator passed with `devices:` from `/dev/serial/by-id/...`; no `--privileged`. Adapter, path and baud are config values.
* Mosquitto requires auth, with a separate user and ACL per client; MQTT is not published.
* Z2M `network_key`, `pan_id`, `ext_pan_id`: `GENERATE`.
* Only the proxy (and the LAN-only Z2M frontend) publish host ports; timezone is config.
