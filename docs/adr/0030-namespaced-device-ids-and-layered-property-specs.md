---
status: accepted
date: 2026-12-07
---

# Namespaced device IDs, and property specs resolved in layers

Part of [ADR-0029](0029-radios-as-transport-plug-ins.md). Replaces ADR-0001's "devices are keyed
by IEEE address" and its rendering from `exposes` alone. The behavior is specified in
[docs/specs/transports.md](../specs/transports.md).

## Audience

Whoever writes a transport and has to choose a device's ID and describe its properties, and
whoever changes the code that reads a device's properties.

## Context and Problem Statement

Devices are keyed by IEEE address (ADR-0001), stored in every table that names a device, in
stored panel settings and in alert keys. A LoRaWAN device has a DevEUI instead, and a DIY gateway
names its devices however it likes; nothing stops two radios producing the same string.

A device's properties are `PropertySpec`s flattened from Zigbee2MQTT's `exposes`
(`app/src/zbui/catalog.py`), with `infer_spec` filling in plain numbers and booleans the
`exposes` do not describe. LoRaWAN devices describe nothing about themselves: a network server
hands over whatever its payload decoder produced. Without another source, a LoRaWAN temperature
would have no unit and no label.

## Considered Options

* IDs: namespaced (`zigbee:<ieee>`, `lora:<DevEUI>`); or a separate transport column with the
  bare ID; or a generated surrogate key.
* Specs: one source per transport; or layers, most specific first.

## Decision Outcome

Chosen options (owner, 2026-12-07):

* **IDs are namespaced**: `zigbee:<ieee>`, `lora:<DevEUI>`, and one namespace per transport that
  needs its own. Existing rows are rewritten by a migration. The owner's instance is the only
  install, so the migration is a plain rewrite with no careful upgrade path.
* **The `PropertySpec` shape stays**, with its Zigbee2MQTT names made neutral (an `exposes`
  entry becomes a property spec).
* **A property's spec is resolved in layers, the most specific winning**: an admin's override in
  the UI, then a per-model profile, then the device's self-description (Zigbee2MQTT's `exposes`,
  or an optional meta message in the generic schema), then inference (`infer_spec`). The first
  version ships the override, self-description and inference layers; profiles, matched on The
  Things Network's brand and model or ChirpStack's device profile name, come later.

### Consequences

* Good: an ID says which radio it came from, and two radios cannot collide.
* Good: a device that describes nothing can still get a unit, a label and a type from an admin,
  without code.
* Bad: the migration rewrites every stored reading's device ID once; on TimescaleDB that touches
  compressed chunks.
* Bad: until profiles land, every LoRaWAN device's properties are described by hand, one device
  at a time.
* Neutral: a device ID now contains a colon, which the web app encodes in URLs.
