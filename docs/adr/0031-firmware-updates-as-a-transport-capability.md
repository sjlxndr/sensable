---
status: accepted
date: 2026-12-09
---

# Firmware updates are a transport capability

Amends [ADR-0022](0022-device-administration-from-the-zbui-ui.md) (its Decided line keeping
OTA firmware in the Zigbee2MQTT frontend), [ADR-0015](0015-pairing-from-the-zbui-ui.md) (OTA in
its Out of scope), [ADR-0023](0023-track-what-zbui-asked-for.md) (OTA in its Out of scope) and
[ADR-0007](0007-z2m-frontend-lan-only.md) (OTA no longer only in the LAN-only frontend). Builds on
[ADR-0029](0029-radios-as-transport-plug-ins.md): firmware updates join the optional features a
transport declares.

## Audience

The owner, who settled the decisions below, and whoever writes the spec that follows, who takes
the decided shape and the conflicts from here. Later, whoever adds a transport and needs to know
what it must provide to offer firmware updates.

## Context and Problem Statement

The requirement as stated by the owner (2026-12-09): an admin can push firmware updates to
devices from Sensable, on whatever transport can support it, through one standardized interface
with a pluggable integration per transport.

Today OTA firmware is reachable only through the Zigbee2MQTT frontend, which ADR-0007 keeps
LAN-only by default because it can "push OTA firmware". ADR-0022 decided (owner, 2026-12-03)
that OTA, bindings, groups and blocking on remove stay there.

Sensable already stores Zigbee2MQTT's update status: `update` and `update_available` are in
`DIAGNOSTIC` in `app/src/sensable/properties.py`. Of the transports ADR-0029 puts in scope,
only Zigbee2MQTT has an OTA request Sensable could send over MQTT today. The others differ in
where the firmware comes from:

* **Zigbee2MQTT** checks for and downloads a device's firmware itself; the client only asks it
  to check or to update.
* **A DIY gateway** (generic JSON) does whatever its own firmware implements. Tasmota, for one,
  takes an MQTT command that has the device download an image from a URL someone supplies.
* **LoRaWAN** (ChirpStack, The Things Network) has a firmware-update standard (FUOTA), which few
  off-the-shelf sensors support and which runs outside the network server's ordinary downlinks.

The Zigbee2MQTT, Tasmota and FUOTA points were checked against those projects' documentation
(2026-12-09), not against a device. Zigbee2MQTT documents the `update` property's `state`
(`idle`, `available`, `scheduled`, `updating`), `progress` and `remaining`; the version, release
notes and source fields below come from a message captured from the owner's sensor.

## Where these conflict

* **Remote OTA against ADR-0007.** ADR-0007 judged remote network control not worth the risk by
  default. An OTA control in Sensable is behind Pomerium and the `admin` role, so it is reachable
  from wherever Sensable is. A feature flag, off by default (Decided), settles it the way ADR-0015
  and ADR-0010 settled the same tension for pairing and device control.
* **The MQTT grant against z2m-maintenance's Threat model.** Refusal 6 in
  [z2m-maintenance.md](../specs/z2m-maintenance.md) held the app's MQTT user to five
  `bridge/request/` topics, and `test_setup.py` asserts the whole grant. Zigbee2MQTT's OTA
  requests widen it; the spec names each topic and moves that test.
* **One interface against one implementation.** Only Zigbee2MQTT implements the capability at
  first, and an interface drawn from a single example tends to fit only that example. The spec
  checks the interface on paper against a second, supplied-image flow (Tasmota's) without
  building it.
* **A long-running action against ADR-0023's command tracking.** Commands are resent three times
  15 s apart and tracked in memory; an update runs for minutes or longer and must not be resent.
  It is tracked the way re-interview and reconfigure are
  ([maintenance-tracking.md](../specs/maintenance-tracking.md)): requested, then tracked in the
  background until the transport answers, while the status shows its progress.
* **A neutral status against "the core names no transport".** The core defines the update
  status shape and the UI draws it; each transport maps its own messages into it. Zigbee2MQTT's
  `update` property becomes that transport's input to the status, no longer only a property
  marked diagnostic.

## Considered Options

* Keep OTA in the Zigbee2MQTT frontend (ADR-0022 as it stands).
* OTA for Zigbee2MQTT only, in its transport folder, as re-interview and reconfigure are.
* A firmware-update capability in the transport contract, which any transport may implement.

## Decision Outcome

Chosen option: "a firmware-update capability in the transport contract" (owner, 2026-12-09).
Zigbee2MQTT is the first transport to implement it.

The shape the spec starts from:

* A `firmware` value in `Capability` in `app/src/sensable/transports/__init__.py`, and an
  optional interface beside `Renames` and `Removes` with two actions: check a device for an
  update, and start one.
* A neutral update status per device, computed by the transport from the device's stored state
  ([firmware-updates.md](../specs/firmware-updates.md)): installed version, available version,
  and a state (up to date, available, scheduled, updating with progress), with the available
  release's notes and source when the transport reports them (owner, 2026-12-09). A failed
  update is the outcome of the request Sensable sent, not a state.
  A Sonoff sensor's `update` property, captured by the owner, reads
  `{"installed_version":4101,"latest_version":4103,"state":"available","latest_release_notes":
  "...","latest_source":"https://raw.githubusercontent.com/Koenkk/zigbee-OTA/master/images/..."}`.
  The release notes and source are third-party text: the UI shows them as text, never as
  markup, and the source as a link only when it is `https`. The spec maps Zigbee2MQTT's states
  onto these, `scheduled` included, and says where `failed` comes from, since Zigbee2MQTT
  documents no such state.
* Both actions need the `admin` role and the feature flag (Decided), are audited with the
  principal, and are tracked in the background until the transport answers, never resent.
* The UI shows the controls only for a device whose transport declares the capability.
* A built-in alert, `firmware_update`, beside `offline`, `stale` and `battery_low` in
  `AlertSettings` (`app/src/sensable/alert_config.py`): raised while a device's status says an
  update is available, cleared when it no longer does, with the same on switch, severity and
  per-device override as the others, and off by default (owner, 2026-12-09). The spec names its
  rule ID, which the built-ins write hyphenated (`battery-low`), and the alert specs it amends.

### Consequences

* Good: an admin updates firmware where they already manage devices, and a transport added
  later offers updates without a core change.
* Good: update status is drawn the same way for every transport.
* Bad: firmware, which is third-party code, can be pushed from outside the LAN; a failed update
  can leave a device unusable until it is reflashed by hand. The spec carries a Threat model.
* Bad: the app's MQTT user gains at least one more `bridge/request/` topic.
* Neutral: the Zigbee2MQTT frontend keeps its OTA controls; this adds a second way, as ADR-0015
  did for pairing. Zigbee2MQTT already reaches the Internet for firmware: it sits on the `edge`
  network as well as the internal `mqtt` one (`compose.yaml`).
* ADR-0022, ADR-0015, ADR-0023 and ADR-0007 each carry an "Amended by" line, and the Out of
  scope lines in [z2m-maintenance.md](../specs/z2m-maintenance.md) and
  [maintenance-tracking.md](../specs/maintenance-tracking.md) point here.

## Decided

* **Where the firmware comes from** (owner, 2026-12-09). The interface allows for both firmware
  the transport finds itself (Zigbee2MQTT) and an image an admin supplies (a URL or an upload),
  which Tasmota-style devices need. The first spec implements only transport-found firmware;
  supplying an image, with the trust boundary it brings, waits for a transport that needs it.
* **A feature flag** (owner, 2026-12-09). Firmware updates sit behind a flag, off by default,
  as well as the `admin` role, as pairing (ADR-0015) and device control (ADR-0010) do, and unlike
  re-interview and reconfigure (ADR-0022). An update can leave a device unusable, and the control
  is reachable from outside the LAN. With the flag off, both actions answer 403 and the UI shows
  no controls.
* **What the flag does not cover.** The update status and the `firmware_update` alert read
  only what the transport already reports, so they work with the flag off; the flag gates
  checking for and starting an update.

## Open decisions

None.
