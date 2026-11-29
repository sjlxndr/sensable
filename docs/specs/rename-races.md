# Spec: a rename neither resolves a stale alert nor leaves a placeholder device

Status: draft (issues #54 and #55).

**Audience:** whoever implements or reviews the fix for #54 and #55, and later whoever changes how
ingest treats state and availability messages. It says which messages a rename produces, which
of them zbui counts as news from the device, and what happens to availability that arrives for a
name zbui does not know yet.

## Problem

What Zigbee2MQTT 2.14.3 (the pinned image) does on a rename, read from its shipped code
(`renameEntity` in `dist/extension/bridge.js`, `publishEntityState` in `dist/controller.js`, the
`onEntityRenamed` listener in `dist/extension/availability.js`):

1. It saves the new name and publishes an empty retained message to the old state topic.
2. It emits the rename event without awaiting its listeners. The availability listener publishes
   an empty retained message to the old availability topic, then the device's availability under
   the new name.
3. It publishes `bridge/devices` with the new name.
4. It republishes the device's cached state under the new name. `publishEntityState` adds
   `last_seen`, formatted from `entity.zh.lastSeen`, the time of the device's last real message
   (setup renders `advanced.last_seen: ISO_8601`).
5. It answers on `bridge/response/device/rename`.

Two things go wrong in zbui:

- **#54.** `Ingest._state` takes step 4 as a fresh report: it sets `last_seen` to the rename time,
  stores a reading and calls `AlertEngine.on_values`, which resolves a firing stale alert. The
  subscribers get a "resolved" push although the device sent nothing.
- **#55.** Step 2 can arrive before step 3. `Ingest._availability` then calls
  `Registry.resolve_topic_name`, which does not know the new name and creates an `unknown-...`
  placeholder device. If the device is offline, `AlertEngine.on_availability` fires an offline
  alert for that placeholder. When step 3 arrives, `Registry.apply_catalog` drops the placeholder
  from the registry, but its alert state and storage row stay.

Both happen for renames made in the Zigbee2MQTT frontend too. ADR-0016 accepted #54 for now and
deferred both.

## Behavior

### A republished state is not a report (#54)

`Ingest._state` treats a state message as a **republish** when both hold:

- the payload has a `last_seen` that is a string, and
- every key in the payload, `last_seen` included, already has the same value in the device's
  stored state (`Device.state`, which merges every earlier payload and survives restarts as
  `last_state`).

Step 4 meets both when nothing has arrived from the device since its last report: it carries the
cached values and the same `last_seen`. A real report from the device changes `last_seen`, so it
is never a republish. If step 4 carries any value that differs from the stored state, it counts
as a report, as today.

A republish changes nothing: no reading is stored, `last_seen` and `Device.state` stay as they
were, nothing is published on the bus, and the alert engine is not called. It is counted in
`zbui_mqtt_messages_total` with the label `republished`.

A payload without a string `last_seen` is a report, as today. That covers the simulator, which
sends none, and a Zigbee2MQTT whose `advanced.last_seen` an operator has set to `disable`.

### Availability for an unknown name waits for the catalog (#55)

When an availability message names a device the registry does not know (`Registry.by_name` has
no entry), `Ingest._availability` creates no placeholder. It holds the latest state and the time
it arrived, per name.

When `bridge/devices` arrives, after `Registry.apply_catalog`, each held entry whose name the
catalog now gives a device is applied to that device as if it had just arrived, with its original
time: the registry and storage get it, the bus publishes it, and `AlertEngine.on_availability`
sees it. Entries whose names the catalog does not list are discarded, so a held state is never
applied to a device that takes the name later.

Availability for a name the registry already knows, including a placeholder created by a state
message, is handled as today.

The same rule covers a device's first appearance: retained availability that arrives before the
retained `bridge/devices` on startup now reaches the device. Today it lands on a placeholder that
`apply_catalog` drops, and the device has no availability until Zigbee2MQTT publishes it again.

## Threat model

- **What crosses:** MQTT messages under `<base>/` from Zigbee2MQTT. Zigbee2MQTT controls topic
  names and `last_seen`. Payload values can come from devices, which nobody here controls.
- **Who can publish there:** the broker's ACL allows writes under `<base>/` to `zigbee2mqtt`, and
  to `simulator` when the `dev` profile is on (`render_mosquitto` in `app/src/zbui/setup.py`).
- **What must be refused:**
  - A `last_seen` that is missing, not a string, or a string that differs from the stored one
    must not make a message a republish. Bad input never drops a report.
  - Held availability must not grow without bound: each catalog clears it, and only the ACL's
    writers can add to it.
- CI already runs `gitleaks` for secrets and `npm audit` for the frontend's dependencies. Python
  dependency scanning is issue #38, already open, so this spec files nothing new.

## Scope

### In scope (acceptance criteria)

Tests in `app/tests/`, feeding messages in Zigbee2MQTT's order:

1. With a stale alert firing for a device, the rename sequence (empty old state topic,
   `bridge/devices` with the new name, the republished state with the same `last_seen`) leaves
   the alert firing. It adds no "resolved" event and no reading, and leaves `last_seen` as it was.
2. A report after the rename, with a newer `last_seen`, resolves that alert.
3. A payload with the stored `last_seen` but a changed value is a report.
4. A payload whose `last_seen` is a number, or is absent, is a report.
5. An availability message under the new name before `bridge/devices` creates no `unknown-...`
   device and no alert. After `bridge/devices`, the renamed device has that availability, with
   the time it arrived. An offline device with a firing offline alert keeps that one alert, with
   no second "fired".
6. Availability for a name that the next `bridge/devices` does not list creates no device. A
   device given that name by a later `bridge/devices` does not get the held state.
7. Retained availability for a new device that arrives before its first `bridge/devices` reaches
   the device.
8. `docs/adr/0016-rename-devices-from-the-zbui-ui.md` no longer describes either case as accepted
   or deferred, and points here. `CHANGELOG.md` gets a *Fixed* line.

### Out of scope

- The simulator answering renames (#56).
- Group renames: zbui ignores `bridge/groups`, and a group's name is not a device's.
- State messages that arrive before `bridge/devices`: placeholders and their merge in
  `apply_catalog` are unchanged.
- The `unknown-...` rows and alert states that placeholders left behind before this change.

### Deferred

None.

### Assumptions

- The rename sequence and `last_seen` source above were read from the `koenkk/zigbee2mqtt:2.14.3`
  image's `dist/` on 2026-11-28. A Zigbee2MQTT update that changes `publishEntityState` or
  `renameEntity` needs this spec rechecked.
- Equality, not "not later than", decides a republish. A clock that jumps back on the
  Zigbee2MQTT host would make "not later than" drop real reports, and equality cannot.
- Two real messages within the same millisecond, with identical values, count as one report. Both
  messages say the same thing, so nothing is lost.
- Held availability keeps the time it arrived, not the time the catalog applied it, since that
  is when Zigbee2MQTT reported it.
- Setup renders `last_seen: ISO_8601`, but Zigbee2MQTT owns `configuration.yaml` once setup
  creates it. An operator who turns `last_seen` off keeps today's behavior for #54.
