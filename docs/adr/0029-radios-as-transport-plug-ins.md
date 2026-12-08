---
status: accepted
date: 2026-12-07
---

# Radios are transport plug-ins, found by discovery

Supersedes [ADR-0001](0001-general-purpose-zigbee2mqtt-app.md). Amends
[ADR-0026](0026-remote-settings-behind-a-transport-interface.md): the transport interface covers
readings, the catalog and commands as well as settings. Amends
[ADR-0023](0023-track-what-zbui-asked-for.md) for devices whose transport delivers writes late.
Amends [ADR-0012](0012-compose-mosquitto-z2m-baseline.md): the app needs Zigbee2MQTT only when
its transport is enabled, and its container keeps its `zigbee` profile; Mosquitto runs as before.
The device model it relies on is
[ADR-0030](0030-namespaced-device-ids-and-layered-property-specs.md); the behavior is specified
in [docs/specs/transports.md](../specs/transports.md).

## Audience

Whoever adds a radio (a transport) to Sensable and needs to know what it must provide, whoever
changes the core and needs to know what it may assume about a device, and whoever reviews why
Zigbee-only features live where they do.

## Context and Problem Statement

ADR-0001 made the app general purpose within Zigbee2MQTT: devices come from
`zigbee2mqtt/bridge/devices` and are drawn from their `exposes`. The owner (2026-12-07) wants
other radios too: DIY gateways (ESP-NOW, ESPHome, Tasmota) and LoRaWAN through ChirpStack or The
Things Network. ADR-0026 put settings behind a transport interface and left ingest and the
catalog Zigbee2MQTT-specific "until a second radio needs them generic". Four radios now do.

Every one of them reaches Sensable over MQTT, but each with its own topics, payloads, broker and
credentials: Zigbee2MQTT and a DIY gateway on the bundled Mosquitto, ChirpStack on its own
broker, The Things Network on a cloud broker that takes an application API key.

## Considered Options

* Transports as in-app plug-ins found by discovery, like panel kinds.
* A bridge container per radio that republishes everything in Zigbee2MQTT's shape.
* One generic JSON schema only, with every other radio translated outside Sensable.

## Decision Outcome

Chosen option: "in-app plug-ins found by discovery" (owner, 2026-12-07). A transport is a folder
under `app/src/sensable/transports/<kind>/`, with any UI of its own under
`web/src/transports/<kind>/`, found the way panel kinds are
([kind-add-ons.md](../specs/kind-add-ons.md)). The core names no transport. A transport provides:

* the MQTT subscriptions it needs, and a parser that turns each message into neutral events:
  a device seen (with what it says about itself), a report of values, a change of availability;
* catalog information: device name, model, vendor, power source and property specs;
* commands and settings writes, and whether a later report confirms them;
* capability flags saying which optional features it supports (pairing, rename, remove,
  maintenance, the raw-message view, a complete device list, commands, settings), and whether a
  given device takes writes late.

Each enabled transport gets its own MQTT connection, with its own URL and credentials.
Zigbee2MQTT and the generic JSON transport use the bundled Mosquitto. The transports in scope are
Zigbee2MQTT, generic JSON over MQTT, ChirpStack and The Things Network. With no LoRaWAN hardware
yet, ChirpStack and The Things Network are built against their documented payloads, fixtures and
the simulator, and marked experimental until tested on hardware.

Zigbee2MQTT and the coordinator become optional: a transport that needs a container has a Compose
profile, and setup checks only the enabled transports. Features only Zigbee2MQTT can offer
(pairing, rename and remove through the bridge, re-interview and reconfigure, the raw-message
view, the Zigbee2MQTT frontend route, the bridge's status) move into its folder. Pairing stays
Zigbee-only; a device on another transport appears when it first reports.

A command to a device that takes writes late (LoRaWAN class A takes a downlink only after its
next uplink) is stored and tracked the way ADR-0026 tracks a settings change: pending, confirmed
by a later report, ended after a limit. Unlike ADR-0026, a write to such a device, command or
setting, is sent once and never resent, since the network server already queues it. Commands to
every other device keep ADR-0023's in-memory tracking.

### Consequences

* Good: a new radio is a folder, and no core file changes to add it.
* Good: one code path stores readings, raises alerts and tracks writes for every radio.
* Good: an install without Zigbee runs no Zigbee2MQTT and needs no coordinator.
* Bad: the core loses its direct knowledge of Zigbee2MQTT, so the ingest, catalog and admin
  code it has now must be moved behind the interface before a second transport can land.
* Bad: ChirpStack and The Things Network ship untested on real radios; their fixtures are only as
  right as the documentation they are written from.
* Neutral: a bridge container per radio was rejected because it would force every radio into
  Zigbee2MQTT's shape, including its friendly-name topics, and add a container per radio.
