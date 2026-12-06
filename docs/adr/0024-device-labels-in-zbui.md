---
status: accepted
date: 2026-12-05
---

# Device labels kept in zbui's database

Amends [ADR-0016](0016-rename-devices-from-the-zbui-ui.md), whose considered option "A zbui-only
label stored in zbui's database" it adopts beside renaming, not in place of it. Decision D11 of
[the configurability plan](../plans/configurability.md).

## Audience

Whoever implements [the device-labels spec](../specs/device-labels.md), and admins choosing
between renaming a device and labelling it.

## Context and Problem Statement

A device's display name in zbui is `devices.<key>.label` in `config/zbui.yaml`, or else its
Zigbee2MQTT friendly name. ADR-0016 lets an admin rename the device in Zigbee2MQTT from zbui and
rejected a zbui-only label, so a label still takes an edit of the file and a restart. The goal
of the configurability plan is that no routine change needs the file. The owner's install labels
every device in the file, keyed by friendly name.

## Decision Drivers

* No routine change needs `config/zbui.yaml` (the plan's goal), and the file only seeds a fresh
  install.
* The names shown today do not change when the label moves.
* A Zigbee2MQTT rename changes MQTT topics, which other subscribers and rules by name depend on
  (ADR-0016, "Other MQTT consumers"), so it is not a substitute for a display name.

### Where these conflict

* **Two names.** A label and a friendly name can disagree. That is already true with a file
  label; the device page shows both, and ADR-0016's rename form says which one zbui shows.
* **Seeding an install already switched.** Device settings may already be in the database
  (ADR-0018 phase 1), where the switch did not copy labels. Keeping the names shown means
  copying labels once at start, outside the switch, with no admin present.

## Considered Options

* A label in zbui's database, under the device-settings switch
* Retire labels: the Zigbee2MQTT friendly name is the only name
* Leave labels in the file

## Decision Outcome

Chosen option: "A label in zbui's database, under the device-settings switch". It removes the
last routine per-device value from the file without touching MQTT topics.

Retiring labels would make every display-name change a rename, with the topic changes ADR-0016
describes. Leaving labels in the file keeps a routine value there.

### Consequences

* The label is a device setting: stored with `hidden`, `stale_after`, `designation` and
  `card_properties`, keyed by IEEE address, and set by an admin on the device's page. It
  survives a Zigbee2MQTT rename, which a file entry keyed by friendly name did not.
* The device-settings switch copies labels; on an install already switched, labels are copied
  once at start. After either, the file's labels are ignored, and zbui warns at start while it
  still sets any.
* ADR-0016's rename form, which named `devices.<IEEE>.label`, names the stored label once labels
  are in the database. ADR-0018's note that `label` is covered by ADR-0016 no longer holds:
  `label` moves with the device-settings switch.

## More Information

[Spec](../specs/device-labels.md).
