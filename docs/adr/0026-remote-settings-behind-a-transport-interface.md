---
status: accepted
date: 2026-12-06
---

# Device control changes remote settings through a transport interface

Amended by [ADR-0029](0029-radios-as-transport-plug-ins.md): the transport interface also covers
readings, the catalog and commands, and transports are plug-ins found by discovery.

Amends [ADR-0010](0010-device-control-feature-flag.md): device control also changes the
settings stored on a device. Amends [ADR-0023](0023-track-what-zbui-asked-for.md) for settings
only: a settings change is stored and outlives a restart, where a command intent is held in
memory. The behavior is specified in [docs/specs/remote-settings.md](../specs/remote-settings.md).

## Audience

Whoever adds a radio other than Zigbee (LoRa, for example) and needs to know what it must
provide for device control to change its devices' settings, and whoever reviews why settings
are tracked differently from commands.

## Context and Problem Statement

The owner (2026-12-06) asked that device control change settings on remote devices, for
Zigbee, "but also be generic/indirected enough that it could work with other types of devices
(LoRA for example)". Every device zbui knows comes through Zigbee2MQTT, and ingest, the catalog
and commands are written against it. A write to a device has no acknowledgement on either
radio: a Zigbee2MQTT `set` is confirmed only by a later state message
([ADR-0023](0023-track-what-zbui-asked-for.md)), and a LoRaWAN class A device takes a downlink
only after its next uplink, which may be hours away.

## Considered Options

* A transport interface for settings only; Zigbee2MQTT its first implementation.
* Transports as discovered plug-ins for readings, the catalog, commands and settings alike.
* A protocol-neutral API shape, with the Zigbee2MQTT code called directly.

## Decision Outcome

Chosen option: "a transport interface for settings only" (owner, 2026-12-06). Changing a
setting, its routes and the device page speak to an interface that lists a device's settings
in a neutral shape, writes one, and says whether a report confirms it. A second radio adds an
implementation, plus its own way in for readings, without changing the settings code. Ingest
and the catalog stay Zigbee2MQTT-specific until a second radio needs them generic.

A settings change is stored and tracked until a report confirms it, sent again when the device
next reports, and ended as not confirmed after a limit, 24 h by default (owner, 2026-12-06,
with the figure an assumption of the spec), rather than held in
memory for seconds as a command is, so it survives a sleeping device, a LoRa uplink interval
and a restart.

### Consequences

* Good: a LoRa transport is one implementation of a four-method interface for settings, once
  its devices are in the registry.
* Good: one path writes a setting, and it is audited and tracked the same way for every radio.
* Bad: until ingest is generic, a second radio still needs its own ingest before its devices
  appear in zbui at all, and the interface takes a registry `Device`, whose properties are
  Zigbee2MQTT-shaped (`PropertySpec`), so that ingest must build its devices in that shape.
* Bad: a change can land up to 24 h after it was asked for, across a restart, which ADR-0023
  avoided for commands; a setting is configuration rather than a state a person at the device
  changes, and the limit bounds how late it lands.
* Neutral: the commands route stops writing a property a transport lists as a setting.
