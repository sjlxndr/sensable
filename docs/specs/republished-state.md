# Spec: a republished state is not news from the device

Status: draft (issue #54).

**Audience:** whoever implements or reviews the fix for #54, and later whoever changes how ingest
treats state messages. It says which state messages zbui counts as news from the device, and why
the rest are told apart by `last_seen`.

## Problem

What Zigbee2MQTT 2.14.3 (the pinned image) does on a rename, read from its shipped code
(`renameEntity` in `dist/extension/bridge.js`, `publishEntityState` in `dist/controller.js`, the
`onEntityRenamed` listener in `dist/extension/availability.js`):

1. It saves the new name and publishes an empty retained message to the old state topic.
2. It emits the rename event. The availability listener starts publishing an empty retained
   message to the old availability topic, at QoS 1, and waits for the broker's acknowledgement.
3. Without waiting for the listener, it publishes `bridge/devices` with the new name.
4. It republishes the device's cached state under the new name. `publishEntityState` adds
   `last_seen`, formatted from `entity.zh.lastSeen`, the time Zigbee2MQTT last heard from the
   device (setup renders `advanced.last_seen: ISO_8601`).
5. It answers on `bridge/response/device/rename`.

The availability listener publishes the device's availability under the new name only after the
acknowledgement in step 2, so that message arrives after `bridge/devices`.

`Ingest._state` takes step 4 as a fresh report: it sets `last_seen` to the rename time, stores
the message and its readings, and calls `AlertEngine.on_values`, which resolves a firing stale
alert. Subscribers get a "resolved" push although the device sent nothing, and the alert fires
again `stale_after` later. This happens for renames made in the Zigbee2MQTT frontend too.
ADR-0016 accepted it for now and deferred it as #54.

Zigbee2MQTT sends the same kind of message on every start: with `cache_state_send_on_startup`
(default on) it publishes each device's cached state through `publishEntityState`, so a
Zigbee2MQTT restart resolves every firing stale alert in the same way.

## Behavior

`Ingest._state` treats a state message as a **republish** when both hold:

- the payload has a `last_seen` that is a string, and
- every key in the payload, `last_seen` included, already has the same value in the device's
  stored state (`Device.state`, which merges every earlier payload and survives restarts as
  `last_state`).

A rename's step 4 and a Zigbee2MQTT restart's cached publish meet both when zbui has seen the
device's last report: they carry the cached values and the same `last_seen`. A new report from
the device carries a new `last_seen`, so it is never a republish. If zbui missed a report, for
example while it was down, the republish differs from the stored state and counts as a report,
as today.

A republish changes nothing: no message or reading is stored, `last_seen` and `Device.state` stay
as they were, nothing is published on the bus, and the alert engine is not called. It is counted
in `zbui_mqtt_messages_total` with the kind `republished` instead of `state`.

A payload without a string `last_seen` is a report, as today. That covers the simulator, which
sends none, and a Zigbee2MQTT whose `advanced.last_seen` is `disable` or `epoch` (a number).

## Threat model

- **What crosses:** MQTT state messages under `<base>/` from Zigbee2MQTT. Zigbee2MQTT sets the
  topic names and `last_seen`. Payload values come from devices, which nobody here controls.
- **Who can publish there:** the broker's ACL allows writes under `<base>/` to `zigbee2mqtt`, and
  to `simulator` when the `dev` profile is on (`render_mosquitto` in `app/src/zbui/setup.py`).
- **What must be refused:** a `last_seen` that is missing, not a string, or a string other than
  the stored one must not make a message a republish, and neither must any value that differs
  from the stored state. Bad input never drops a report.
- CI already runs `gitleaks` for secrets and `npm audit` for the frontend's dependencies. Python
  dependency scanning is issue #38, already open, so this spec files nothing new.

## Scope

### In scope (acceptance criteria)

Tests in `app/tests/`, with the rename test double (`FakeZ2M` in `app/tests/test_rename.py`)
republishing the device's last payload with its `last_seen`, as Zigbee2MQTT does:

1. With a stale alert firing for a device, a rename leaves the alert firing. It adds no
   "resolved" event, no message and no reading, and leaves `last_seen` as it was.
2. A report after the rename, with a newer `last_seen`, resolves that alert.
3. A payload with the stored `last_seen` but a changed value is a report.
4. A payload whose `last_seen` is a number, or is absent, is a report.
5. `docs/adr/0016-rename-devices-from-the-zbui-ui.md` no longer describes the republished state
   as accepted or deferred, points here, and no longer says availability under the new name can
   arrive before `bridge/devices`. `CHANGELOG.md` gets a *Fixed* line.

### Out of scope

- Availability under a new name arriving before `bridge/devices` (#55): Zigbee2MQTT 2.14.3 sends
  it after, as above, and Mosquitto 2.1.4 delivers retained `bridge/` topics to a new subscriber
  before any device's. #55 is closed with that evidence.
- The simulator answering renames (#56).
- `last_seen` messages that Zigbee2MQTT publishes when it hears from a device without new
  values: they carry a new `last_seen`, so they stay reports, as today.

### Deferred

None.

### Assumptions

- The rename sequence, the startup publish and the `last_seen` source were read from the
  `koenkk/zigbee2mqtt:2.14.3` image's `dist/` on 2026-11-28. A Zigbee2MQTT update that changes
  `publishEntityState`, `renameEntity` or `publishCached` needs this spec rechecked.
- Equality, not "not later than", decides a republish. A clock that jumps back on the
  Zigbee2MQTT host would make "not later than" drop real reports, and equality cannot.
- Two reports with the same `last_seen` (millisecond resolution) and the same values count as
  one. Both say the same thing, so nothing is lost.
- A Zigbee2MQTT restart no longer resolves stale alerts or refreshes `last_seen`. A restart is
  not news from the devices either, so this is the same fix, not a side effect to avoid.
- Setup renders `last_seen: ISO_8601`, but Zigbee2MQTT owns `configuration.yaml` once setup
  creates it. An operator who changes `last_seen` to `disable` or `epoch` keeps today's
  behavior.
