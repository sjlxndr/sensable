# Spec: a republished state is not news from the device

Status: implemented (PR #60).

**Audience:** whoever implements or reviews the fix for #54, and later whoever changes how ingest
treats state messages. It says which state messages zbui counts as news from the device, and why
the rest are told apart by `last_seen`.

## Problem

What Zigbee2MQTT 2.14.3 (the pinned image) does on a rename, read from its shipped code
(`renameEntity` in `dist/extension/bridge.js`, `publishEntityState` in `dist/controller.js`, the
`onEntityRenamed` listener in `dist/extension/availability.js`):

1. It saves the new name and publishes an empty retained message to the old state topic.
2. It emits the rename event. When availability is enabled for the device, as setup configures,
   the availability listener starts publishing an empty retained message to the old availability
   topic, at QoS 1, and waits for the broker's acknowledgement.
3. Without waiting for the listener, it publishes `bridge/devices` with the new name.
4. It republishes the device's cached state under the new name. `publishEntityState` adds
   `last_seen`, formatted from `entity.zh.lastSeen`, the time Zigbee2MQTT last heard from the
   device (setup renders `advanced.last_seen: ISO_8601`), and `linkquality` from the latest data
   frame.
5. It answers on `bridge/response/device/rename`.

The availability listener publishes the device's availability under the new name only after the
acknowledgement in step 2, so that message arrives after `bridge/devices`.

`Ingest._state` takes step 4 as a fresh report: it sets `last_seen` to the rename time, stores
the message and its readings, and calls `AlertEngine.on_values`, which resolves a firing stale
alert. Subscribers get a "resolved" push although the device sent nothing, and the alert fires
again `stale_after` later. This happens for renames made in the Zigbee2MQTT frontend too.
ADR-0016 accepted it for now and deferred it as #54.

Two other messages are the same kind:

- **Zigbee2MQTT starting.** With `cache_state` and `cache_state_send_on_startup` (both on by
  default), its start routine in `dist/controller.js` sends each device's cached state through
  `publishEntityState`, with the reason `"publishCached"`. A Zigbee2MQTT restart resolves every
  firing stale alert.
- **zbui subscribing.** For a device with Zigbee2MQTT's `retain` option, the broker delivers its
  last state message again each time `Ingest.run` subscribes: when zbui starts, and after every
  reconnect to the broker.

## Behavior

`Ingest._state` treats a state message as a **republish** when both hold:

- the payload has a `last_seen` that is a string, and
- every key in the payload, `last_seen` included, is present in the device's stored state with
  the same value (`Device.state`, which merges every earlier payload and survives restarts as
  `last_state`).

Values are compared by the JSON text Python's `json` module writes for them, with keys sorted,
so the type counts all the way down: `true` is not `1`, a float `1.0` is not an integer `1`, and
a key absent from the stored state differs from every value, `null` included. A device's first
message is therefore always a report: its stored state has no `last_seen`. The stored state
may hold keys the payload lacks: Zigbee2MQTT does not cache some keys, such as `action`, so its
republish omits them.

The three messages above meet both conditions when zbui has seen the device's last report: they
carry the cached values and the same `last_seen`. A new report from the device carries a new
`last_seen`, so it is never a republish. If zbui missed a report, for example while it was down,
the republish differs from the stored state and counts as a report, as today.

A republish changes nothing: no message or reading is stored, `Device.last_seen` (zbui's receive
time, which the stale check reads) and `Device.state` stay as they were, nothing is published
on the bus, and the alert engine is not called. It is counted in `zbui_mqtt_messages_total`
with the kind `republished` instead of `state`.

A payload without a string `last_seen` is a report, as today. That covers the simulator, which
sends none, and a Zigbee2MQTT whose `advanced.last_seen` is `disable` or `epoch` (a number).

## Threat model

- **What crosses:** MQTT state messages under `<base>/` from Zigbee2MQTT. Zigbee2MQTT sets the
  topic names and `last_seen`. Payload values come from devices, which nobody here controls.
- **Who can publish there:** the broker's ACL allows writes under `<base>/` to `zigbee2mqtt`, and
  to `simulator` when the `dev` profile is on (`render_mosquitto` in `app/src/zbui/setup.py`).
- **What must be refused:** none of these may make a message a republish, so bad input never
  drops a report:
  - a `last_seen` that is missing, not a string, or a string other than the stored one;
  - a value that differs from the stored one, including a nested object or a list that differs;
  - a key the stored state does not have, even with the value `null`;
  - a value of another JSON type that Python compares as equal (`true` against `1`).
- CI already runs `gitleaks` for secrets, `npm audit` for the frontend's dependencies and
  `pip-audit` for the Python environment, so this spec files nothing new.

## Scope

### In scope (acceptance criteria)

The classification and restart tests go in `app/tests/test_ingest.py`, which CI's
`storage-postgres` matrix runs on PostgreSQL and TimescaleDB as well as SQLite. The rename test
goes in `app/tests/test_rename.py`, with the test double `FakeZ2M` republishing what Zigbee2MQTT's
cache would hold: the payloads the test has fed for the device, merged, without the uncached keys
it lists (a subset of `CACHE_IGNORE_PROPERTIES` in `dist/state.js`), with the last `last_seen`.

1. With a stale alert firing for a device, a rename leaves the alert firing. It adds no
   "resolved" event, no message and no reading, and leaves `Device.last_seen` as it was.
2. A republish, fed directly, stores no message, leaves `Device.state` and `Device.last_seen` as
   they were, publishes nothing on the bus and counts as `republished` in
   `zbui_mqtt_messages_total`.
   It is still a republish when the stored state holds `action` and the republish does not.
3. A report with a newer `last_seen` and the same values resolves a firing stale alert.
4. With the stored `last_seen`, each of these is a report: a changed value, a changed nested
   object, a changed list, a key the stored state lacks with the value `null`, `true` where the
   stored value is `1`, and `1.0` where it is `1`. A device's first message with a `last_seen` is
   a report.
5. A payload whose `last_seen` is a number, or is absent, is a report.
6. After the app restarts on the same database, a republish of the state stored before the
   restart is still a republish.
7. `docs/adr/0016-rename-devices-from-the-zbui-ui.md` no longer describes the republished state
   as accepted or deferred, points here, and no longer says availability under the new name can
   arrive before `bridge/devices`. `docs/architecture.md` describes stale as no report from the
   device within `stale_after`, not no message. `CHANGELOG.md` gets a *Fixed* line.

### Out of scope

- Availability under a new name arriving before `bridge/devices` (#55): Zigbee2MQTT 2.14.3 sends
  it after, as above, and Mosquitto 2.1.4 delivers retained `bridge/` topics to a new subscriber
  before any device's. #55 is closed with that evidence.
- The simulator answering renames (#56).
- Messages Zigbee2MQTT publishes for a device without hearing from it, other than the three
  above: the state it assumes after a command, and OTA update status. If one changes a value it
  is a report, as today; if it changes nothing, it is a republish and nothing is lost.
- `last_seen` messages that Zigbee2MQTT publishes when it hears from a device without new
  values: they carry a new `last_seen`, so they stay reports, as today.
- Group state: it has no `last_seen`, so it stays a report, as today. ADR-0016 already leaves
  group renames out.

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
- A value the database does not return exactly as stored (PostgreSQL's JSONB normalizes some
  numbers) makes the next republish a report, as today. That only costs the fix in that one case.
- `linkquality` changes only with a data frame, which also sets `last_seen` and is published, so
  a republish carries the stored pair. If it ever differs, the republish is a report, as today.
- The stale setting's own description ("Alert when a device sends nothing for this long", in
  `AlertDefaults` and `config/zbui.example.yaml`) already describes the new behavior, so it stays.
- `FakeZ2M` drops only the uncached keys it lists. The subset rule treats every uncached key the
  same way, so testing `action` covers the rest.
- Zigbee2MQTT saves its state cache every few minutes and when it stops cleanly. After a crash,
  its startup republish can carry older values than zbui stored. Those differ, so the message is
  a report and overwrites the stored values, as today.
- A Zigbee2MQTT or zbui restart no longer resolves stale alerts or refreshes `last_seen`. A
  restart is not news from the devices either, so this is the same fix, not a side effect.
- Setup renders `last_seen: ISO_8601`, but Zigbee2MQTT owns `configuration.yaml` once setup
  creates it. `ISO_8601_local` is a string too and works the same. An operator who changes
  `last_seen` to `disable` or `epoch` keeps today's behavior.
