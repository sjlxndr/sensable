---
status: superseded by ADR-0029
date: 2026-11-26
---

# General-purpose Zigbee2MQTT app, not a greenhouse app

Superseded by [ADR-0029](0029-radios-as-transport-plug-ins.md) (transports as plug-ins) and
[ADR-0030](0030-namespaced-device-ids-and-layered-property-specs.md) (device IDs and property
specs). Its rule of no domain terms in code still holds.

## Context and Problem Statement

The first deployment monitors a greenhouse, but the project will be open-sourced for any DIY Zigbee user.

## Considered Options

* Greenhouse-specific app
* General-purpose app driven by config and Zigbee2MQTT device metadata

## Decision Outcome

Chosen option: "General-purpose app". Devices are discovered from `zigbee2mqtt/bridge/devices` and rendered from their `exposes` metadata. Locations, labels, thresholds and site name live in config. The greenhouse is a worked example only.

### Consequences

* No domain terms in code or committed config.
* New device types work without code changes; unknown properties are shown as raw values.
* Devices are keyed by IEEE address so renames keep history.
