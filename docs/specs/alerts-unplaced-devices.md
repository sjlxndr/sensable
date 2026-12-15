# Spec: a device with no location raises no alerts

Status: implemented (PR #183).

Amended by [automation-not-followed.md](automation-not-followed.md): a fifth built-in alert,
`automation-not-followed`, with its settings under a `kv` key of its own.

Amended by [firmware-updates.md](firmware-updates.md): the `firmware-update` alert follows the same
rule.

**Audience:** whoever reviews this change, and later whoever changes which devices the alert
engine evaluates (`AlertEngine` in `app/src/zbui/alerts.py`). It says which devices raise no
alerts, what happens to the alerts they already have, and what the device page says.

**Constraints that pull against each other:**

* The owner asked (2026-12-06) that devices that "haven't been configured" raise no alerts
  "when no alerts are configured". The built-in alerts (offline, stale, battery-low) are on for
  every device by default, so a device just joined and not yet set up raises them anyway.
  Resolved: a device that still needs a location raises no alert of any kind, built-in or
  rule, until an admin gives it one. That is the "No location" reason the **Set up devices**
  list already shows (`setupReasons` in `web/src/lib/setup.ts`).
* That list counts a device with no location only once locations are managed in zbui; with
  locations in `config/zbui.yaml`, a device the file places nowhere is not listed, and an
  install may set no locations at all. Resolved: the rule applies only while locations are
  managed in zbui; with locations in the file, every device alerts as before.
* Ending a firing alert normally sends a `resolved` event, which is stored in the history and
  pushed by each user's `resolved` preference, worded as recovery ("is back online", "is
  reporting again": `render` in `app/src/zbui/push.py`). An unplaced device that is still
  offline has not recovered, and existing installs hold such alerts, which end at the first
  start after upgrading (as many as there are, against each user's hourly push cap). Resolved:
  an alert that ends because its device has no location ends silently, with no event, as a
  pending one does.
* A device Zigbee2MQTT does not list (`in_catalog` false, such as an `unknown-` placeholder)
  can never be given a location (`Locations.move` answers 409) and is not on the **Set up
  devices** list. Resolved: the rule applies only to devices in Zigbee2MQTT's list.

## Problem

`AlertEngine` skips a device only when it is hidden (`settings.hidden`) or its alerts are turned off
for it. A device that has joined but has not been set up, such as Plugs 1 to 4 on the owner's site,
raises `offline` and `stale` as soon as it drops off, and those alerts fill the home page's banner
although no one has configured anything for those devices.

## Behavior

1. **Unplaced devices raise nothing.** While locations are managed in zbui (`Layout.database`), a
   device in Zigbee2MQTT's list (`in_catalog`) with no location (`Layout.location_of` answers None)
   is treated as a hidden device is: no rule and no built-in alert is evaluated or raised for it, at
   any of the engine's gates (`rules_for`, `on_values`, `on_availability`, `tick`, `rescope`,
   `_raise_offline`).
2. **Its open alerts end, silently.** `rescope` returns each active alert of an unplaced device to
   ok with no event: no `resolved` row in the history and no push, firing or pending. (A hidden
   device that has a location ends its alerts as before, with `resolved`.) `rescope` already runs
   when a device's location changes, a location is deleted, and locations are moved into zbui
   (`Locations._commit` in `app/src/zbui/layout.py`), and at every start (`build_services` in
   `app/src/zbui/api/app.py`). So an alert ends when its device loses its location, when the move
   into zbui leaves its device unplaced, and, on an existing install, at the first start after
   upgrading. This narrows criterion 12 of
   [ADR-0017](../adr/0017-manage-locations-from-the-zbui-ui.md), where a firing alert whose rule
   stops covering its device records `resolved`: that still holds for a device moved to another
   location, and no longer for one the change leaves with no location, such as the devices of a
   deleted location.
3. **Placing it starts them.** Once the device has a location, its alerts work as for any
   device: `rescope`'s `_raise_offline` fires `offline` at once if it is offline and `offline`
   is on for it, `stale` fires at the next `tick` past its stale-after, and rules and
   battery-low apply to its next reading.
4. **The device page says so.** While the rule in 1 holds for a device, its **Alerts** section
   (`DeviceAlerts.svelte`) shows "No alerts until it has a location." above its controls, which
   stay usable: an admin can set the device's alerts before placing it. That section shows only
   to an admin once alerts are managed in zbui (`Device.svelte`); elsewhere the **Set up
   devices** list's "No location" is what marks the device.

## Acceptance criteria

Criteria 1 to 4 are tests. Those for criteria 1, 2 and 3 fail before the change; the one for
criterion 4, and criterion 2's device that Zigbee2MQTT does not list, pass before it and guard
what must not change.

1. With locations managed in zbui, an unplaced device raises nothing: going offline, sending
   nothing past its stale-after, a reading that breaches a rule matching every device, and a
   low battery reading.
2. Taking a device's location away through the API ends its firing and pending alerts with no
   event; moving locations into zbui ends the alerts of a device the file left unplaced the same
   way; a device not in Zigbee2MQTT's list still raises `offline` with locations in zbui.
3. Giving the device a location through the API fires `offline` at once when it is offline,
   and a breaching reading after that fires the rule.
4. With locations in `config/zbui.yaml`, a device the file places nowhere still raises
   `offline`, as before.
5. The device page's line shows for an unplaced device while locations are managed in zbui,
   and not for a placed one or with locations in the file. A component test.
6. `make test`, the TimescaleDB run and the web checks pass. On the owner's instance, after
   the deploy, Plugs 1 to 4 raise no alerts and the banner no longer lists them.
7. CHANGELOG, README and `docs/architecture.md` (section 6) say that a device with no location
   raises no alerts.

## Out of scope

* A device still named by its address but placed: it alerts. Its name is the other reason on
  the **Set up devices** list, and alerting on it would need a re-check of every alert on every
  rename.
* Devices unplaced while locations come from the file.
* Any change to the per-device "Raise alerts for this device" switch.

## Deferred

None yet.

## Assumptions

* An alert that ends because its device has no location leaves its `fired` row in the history
  with no `resolved` after it; the Alerts page no longer lists it as active.
* The device page's line is a state the admin can act on (place the device), not a note about
  where a setting comes from.
