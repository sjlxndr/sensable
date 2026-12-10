# Spec: a list read in flight never undoes a newer change

Status: implemented (PR #226, PR #228). Fixes
[#194](https://github.com/sjlxndr/sensable/issues/194),
[#190](https://github.com/sjlxndr/sensable/issues/190) and
[#227](https://github.com/sjlxndr/sensable/issues/227). Amends
[maintenance-tracking.md](maintenance-tracking.md) (Behavior 14 and an Assumption),
[firmware-updates.md](firmware-updates.md) (Behavior 12),
[command-tracking.md](command-tracking.md) (Behavior 17 and an Assumption) and
[transports.md](transports.md) (the `transport` live event). The device list
([#227](https://github.com/sjlxndr/sensable/issues/227), Behavior 6) also amends
[firmware-updates.md](firmware-updates.md) (Behavior 20).

## Audience

Whoever reviews this change, and later whoever adds a list the web reads whole and also changes
by live event or from a request's answer. It says what the web keeps when a read sent before a
change answers after it.

**Constraints that pull against each other:**

* A read of a whole list must drop what the server no longer holds (maintenance-tracking.md
  Behavior 14, command-tracking.md's Assumption that a dropped intent cannot linger), yet a read
  sent before a request existed must not drop that request. Resolved: a read drops only what it
  does not list and nothing changed while it was in flight (Behavior 3).
* An event's copy is newer than a read sent before it, yet a read can carry what the event
  leaves out: a request's `error` text, which the web reads the list for after an `error` event.
  Resolved: for the request lists, the two copies merge by the list's own rule with the page's
  copy taken as the newer (Behavior 4).
* A device read sent before a `state` event and answered after it is older in what the event
  changed, yet may be newer in everything else: the `site` or `catalog` event that sent it
  carries a new label or location. Resolved: the page keeps only the fields an event changed
  (Behavior 6).

## The defect

The web reads each of these lists whole, on load, when the stream first opens, on every
reconnect, and at other times (below), and changes single items between reads, from live events
and from the answers to its own requests. A read's answer replaces what the page holds, so a
read sent before a change and answered after it puts the older state back:

* #194: the re-interview e2e step sends a request just after the Devices page loads. If its
  `maintenance` event arrives while the open's `GET /maintenance` read is in flight, the read
  drops the request, and the row shows the earlier request's "Re-interview failed" until the
  new one's end event, never "Re-interviewing…". A store test reproduces the drop; the e2e
  failure is consistent with it, and was seen once.
* #190: the pairing e2e step opens joining just after the page loads. If the `transport` event
  carrying `permit_join` arrives while the open's `GET /site` read is in flight, the read puts the
  closed entry back, and "Joining open" does not show until the transport's next `transport`
  event. A state test reproduces it; the e2e failure (one run in six, slower than the others) is
  consistent with it.
* Firmware requests and command intents are read and merged the same way and have the same
  defect.
* #227: `loadDevices` replaces the whole device list, which `state`, `availability` and
  `firmware` events change in place. A read sent before such an event and answered after it puts
  the older reading, availability or firmware status back until the device's next event.

## Behaviors

1. The lists: maintenance requests (`GET /transports/zigbee2mqtt/maintenance`), firmware requests
   (`GET /firmware/requests`), command intents (`GET /commands`), and `GET /site`'s `transports`,
   whose entries a `transport` event replaces whole by `kind`. Every read of one of these, from
   any call site (load, the stream's first open, reconnect, `reloadSite` on a `site` event, a
   deadline's read, the read after an `error` event), follows this spec. A `/site` read applies
   the rest of its answer as it does now.
2. The page notes the key of each item it changes outside a read: a request's or intent's `id`,
   or a transport entry's `kind`, whether the change came from a live event or from the answer
   to the page's own `POST`. A read is in flight from when it is sent until its answer is
   applied; for `load()`, which applies `/site` after reading several endpoints, that is at least
   until it applies `/site` (the page may go on noting after, unused).
3. When a read's answer is applied, the page holds what the read lists, and also keeps its own
   copy of each item noted after the read was sent that the read does not list. Anything else
   the read does not list is dropped, as now.
4. For a noted item the read does list: a transport entry keeps the page's copy; a request or
   intent merges the read's copy with the page's by the list's own rule (unchanged), taking the
   page's copy as the newer. An item not noted merges as now, the read's copy the newer.
5. Each read treats exactly the items noted after it was sent by Behaviors 3 and 4. Reads that
   overlap or answer out of order each decide by their own send time. A note older than every
   read in flight is no longer needed and can be forgotten.
6. The device list (`GET /devices`, every page of one read) follows Behaviors 2 and 5 by field
   rather than by item, from when its first page is sent until its last page's answer is applied
   or a page fails. A `state` event notes each top-level key of its `state` and the device's
   `last_seen`; an `availability` event notes `availability`; a `firmware` event notes
   `firmware`. When a read's answer is applied, a device the read lists takes the read's copy
   with each field noted after the read was sent, and each noted `state` key, taken from the
   page's copy. A device the read does not list is dropped, noted or not: events change only a
   device the page holds, and a `state` event for one it does not hold reads the list instead.
   Every call site follows this: load, the stream's first open, reconnect, and the reads after a
   `catalog` event, a `site` event and a `state` event for an unknown device.
7. A read that fails, device read or list read, ends like one answered: its notes are no longer
   kept for it.

## Scope

### In scope

Acceptance criteria:

1. For each of the four lists, a test sends a read, changes an item by live event while the read
   is in flight, answers the read with a copy built before the change (the item left out, or for
   a transport entry carried in its older state), and finds the change kept; each fails before
   the change.
2. For each of the three request lists, a test shows an item written from a `POST` answer while a
   read is in flight kept by that read.
3. A test shows a noted request the page holds ended without `error` text, read with that text:
   the held request is ended and its `error` equals the read's.
4. A test shows a read sent after a change, answered without the item, dropping it, and the
   existing tests that a read drops an unlisted item it was sent after still pass
   (`maintenance.test.ts`, `store.test.ts`, `firmware.test.ts`, `commands.test.ts`,
   `state.test.ts`).
5. For each of the three device events, a test sends a device read, applies the event while it is
   in flight, answers the read with a copy built before the event, and finds the event's change
   kept; each fails before the change. Tests show a noted device taking from the read a field the
   event did not change (its label) and a `state` key the event did not carry, a noted device the
   read does not list dropped, and a read sent after a `state` event taking the read's value. A
   test in `reads.test.ts` shows a read that fails no longer seeing changes made after it.
6. `cd web && npm run lint && npm run check && npm run test && npm run build`, and
   `.github/kind-removal`, pass; `make e2e` passes, as a regression check: the e2e steps fail
   too rarely for green runs to show the fix, which criteria 1, 2 and 5 show.
7. The amended specs carry an "Amended by" line; the Assumptions in command-tracking.md and
   maintenance-tracking.md about a read crossing a `POST` are superseded; `CHANGELOG.md` has a
   line under *Unreleased*, which cites #227 for the device list.

### Out of scope

* The device written from the answer to `PUT /devices/{id}/location` (`DeviceLocation.svelte`):
  the move publishes a `site` event, whose device read is sent after the move and brings the new
  location back. Only an older read answering after that one could put the old location back.
* Remote settings: a per-device read replaces only its component's own state, and never writes or
  drops the held requests (`app.remoteRequests`).
* The server side: no route, event or payload changes.
* Lengthening e2e timeouts.

### Deferred

None.

### Assumptions

* One shared helper in `web/src/lib/` serves all four lists, each keeping its own merge rule; the
  device list shares its `Changes` (below).
* An item noted during a read that the server dropped meanwhile stays until a read sent after its
  last change drops it.
* The helper (`applyRead` and `Changes` in `web/src/lib/reads.ts`) replaces the three per-list
  read functions, and the per-list tests that a read drops what it does not list go through it.
* Each list's owner has one method that holds an item and notes it (`app.holdCommand`,
  `app.holdFirmwareRequest`, `zigbee2mqtt.hold`), used by the event and the `POST` answer alike;
  the firmware `POST` answer now merges with the held copy rather than replacing it.
* Criterion 3's test runs at unit level with each list's real merge rule: in the page, the
  `error` event's own read also brings the text, so a page-level test cannot fail on it.
* A `/site` answer is applied as a `Site` that always carries `transports`; the state tests'
  fixtures without it gained an empty list.
* The device list uses `Changes` with one key per device and field, not `applyRead`, whose unit is
  a whole item. A key is `JSON.stringify([device, ...field])`, the field being `['availability']`,
  `['last_seen']`, `['firmware']` or `['state', key]`, so ids and property names from devices
  cannot collide.
* Behavior 6 lives in `loadDevices`, which every call site calls; the tests send the read from a
  `catalog` event. Overlapping and out-of-order reads are `Changes`' own, tested in
  `reads.test.ts`.
