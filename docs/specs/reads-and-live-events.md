# Spec: a read in flight never undoes a live event

Status: draft. Fixes [#194](https://github.com/sjlxndr/sensable/issues/194) and
[#190](https://github.com/sjlxndr/sensable/issues/190). Amends
[maintenance-tracking.md](maintenance-tracking.md) (Behavior 14),
[firmware-updates.md](firmware-updates.md) (Behavior 12),
[command-tracking.md](command-tracking.md) (Behavior 17 and an Assumption) and
[transports.md](transports.md) (the `transport` live event).

## Audience

Whoever reviews this change, and later whoever adds a list the web reads and also follows by live
event. It says what the web keeps when a read it sent before an event answers after it.

**Constraints that pull against each other:**

* A read of a whole list must drop what the server no longer holds (maintenance-tracking.md
  Behavior 14, command-tracking.md's Assumption that a dropped intent cannot linger), yet a read
  sent before a request existed must not drop that request. Resolved: a read drops only what it
  does not list **and** no event brought while it was in flight (Behavior 2).

## The defect

The web reads each list on load, again when the stream first opens, and on every reconnect, and
applies live events between reads. A read's answer replaces what the page holds. When a read is
in flight as an event arrives, the read's answer, built before the event, replaces the event's
change:

* #194: the re-interview e2e step sends a request just after the Devices page loads; its
  `maintenance` event arrives while the open's `GET /maintenance` read is in flight, the read
  drops the request, and the row shows the earlier request's "Re-interview failed" until the
  new one's end event, never "Re-interviewing…". A store test reproduces the drop.
* #190: the pairing e2e step opens joining just after the page loads; the `transport` event
  carrying `permit_join` arrives while the open's `GET /site` read is in flight, the read puts the
  closed state back, and "Joining open" does not show until the next `transport` event, when
  joining closes. A state test reproduces it.
* Firmware requests (`GET /firmware/requests`) and command intents (`GET /commands`) are read and
  merged the same way and have the same defect.

## Behaviors

1. While a read of one of these lists is in flight, the web notes the key of each item a live
   event brings for that list: a request's or intent's `id`; a transport entry's `kind`.
2. When the read answers, the page holds what the read lists, each merged with its held copy by
   that list's own rule (unchanged), plus the held copy of each item noted while the read was in
   flight that the read does not list. Anything else the read does not list is dropped, as now.
3. The lists: maintenance requests (`GET /transports/zigbee2mqtt/maintenance`), firmware requests
   (`GET /firmware/requests`), command intents (`GET /commands`), and `GET /site`'s `transports`,
   whose entries a `transport` event replaces whole by `kind`. A `/site` read keeps the rest of
   its answer as it is.
4. Where reads of one list overlap, an item noted during any of them is kept by each that answers
   while any is still in flight.

## Scope

### In scope

Acceptance criteria:

1. For each of the four lists, a test holds a read in flight, delivers an event for an item the
   read's answer leaves out or carries in an older state, answers the read, and finds the event's
   item held; each fails before the change.
2. For each request list, the existing test that a read drops a held item it does not list, where
   the item arrived before the read, still passes.
3. `test_reinterview_and_reconfigure` and the two pairing steps of #190
   (`test_adopt_a_joined_device`, `test_rename_that_reorders_set_up_devices_keeps_focus`) pass in
   five consecutive `make e2e` runs.
4. The amended specs carry an "Amended by" line; command-tracking.md's Assumption about a read
   crossing a POST is superseded.

### Out of scope

* Remote settings: their requests are merged one key at a time, with no whole-list read.
* The server side: no route, event or payload changes.
* Lengthening e2e timeouts: neither failure was a slow simulator.

### Deferred

None.

### Assumptions

* One shared helper in `web/src/lib/` serves all four lists, each keeping its own merge rule.
* An item noted during a read and dropped by the server meanwhile lingers until the next read
  or its next event; a later read with no event in flight drops it.
