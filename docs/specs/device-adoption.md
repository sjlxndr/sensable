# Spec: setting up devices on the Administration page

Status: draft. Phase 2 of [ADR-0022](../adr/0022-device-administration-from-the-zbui-ui.md),
which this spec settles "what counts as a device not yet adopted" for. Also closes
[#56](https://github.com/sjlxndr/zbui/issues/56): the simulator answers
`bridge/request/device/rename`.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and the
gate reviewer. Operators land here to learn what "Set up devices" lists and why.

## Constraints and where they conflict

* **"In one step" (ADR-0022) against reuse.** The owner chose one place rather than one form
  (2026-12-03): the device page's rename, location and settings controls, together on the
  Administration page, each saving as it does today. ADR-0022 now says "in one place".
* **Hiding from the device page goes home.** `DeviceSettings.svelte` navigates to `/` after
  hiding a device, which suits the device page, which the hidden device no longer has. On the
  Administration page it would throw the admin off the page they are working through, so the
  component learns to stay (below).
* **The simulator names a joined device after itself.** Zigbee2MQTT names a joined device by its
  IEEE address until someone renames it; the simulator uses the name passed to `zbsim ctl join`.
  An end-to-end test of adoption needs the real behavior, so the simulator changes to match.
* **The end-to-end run keeps pairing off**, and the simulator only lets a device join while
  joining is open. The e2e run turns `features.pairing` on (below).

## Behavior

### Which devices are listed

A device is **not yet set up** when all of these hold:

* it is in the device list an admin sees (`GET /devices`, which leaves out hidden and removed
  devices), and Zigbee2MQTT lists it (`in_catalog`);
* it is not the coordinator (`type` is not `Coordinator`);
* its friendly name is still its IEEE address (`friendly_name` equals `id`), **or** it has no
  location while locations are managed in zbui (`locations_source` is `database`).

While locations are read from `config/zbui.yaml`, only the name counts, since a location can
only be given in that file. Nothing is stored: the list follows the devices, so a device leaves
it once it is named and placed, and devices that joined before this change are listed too.

### The "Set up devices" section

* On `/admin`, second: after Pair devices (when shown), before Edit panels. Shown to an admin
  whether or not pairing is on, since devices also join through `./zbui pair` and the
  Zigbee2MQTT frontend.
* Lists each device not yet set up, in the device list's order, with its label, its vendor and
  model when known, and why it is listed: "Named by its address", "No location", or both.
* Each row has a button "Set up <label>".
* With none listed: "Every device is set up."

### Setting one up

* "Set up <label>" opens a panel below that row, headed "Set up <label>" (`h3`), holding, for
  that device:
  1. **Location** (`DeviceLocation.svelte`), while locations are managed in zbui;
  2. **Rename** (`RenameDevice.svelte`);
  3. **Device settings** (`DeviceSettings.svelte`), while device settings are managed in zbui;
  4. a link "Open <label>'s page" to `/devices/<id>`;
  5. a "Done" button.

  The three controls behave as on the device page, each saving on its own, except for hiding
  (below). Focus moves to the panel's heading when it opens.
* One panel is open at a time: opening another closes the first.
* **The panel stays open while the device is no longer listed**: a device that is renamed and
  placed does not vanish under the admin's hands. Its row stays until the panel closes.
* **Done** closes the panel. Focus returns to the row's "Set up" button, or, when the device is
  no longer listed, to the section's heading, and the section announces "<label> is set up."
* **Hiding from the panel** stays on the Administration page: the panel closes, the device
  leaves the list, focus moves to the section's heading, and the section announces "<label> is
  hidden. Unhide it under Device settings." On the device page, hiding is unchanged.
* A device that leaves the device list while its panel is open (removed, or hidden from another
  tab) closes the panel, with focus on the section's heading.

### The simulator

* **Joining.** A device that joins through `zbsim ctl join <seed> <model>` is named by its IEEE
  address, as Zigbee2MQTT names it; `<seed>` only seeds that address. `zbsim ctl` commands take
  a device's friendly name or its IEEE address.
* **`bridge/request/device/rename`**, as ADR-0016 records Zigbee2MQTT 2.14.3 answering it: `from`
  is a friendly name or IEEE address, `to` is trimmed. It refuses a `to` that is empty, starts or
  ends with `/`, contains a control character, ends with `/` and optional digits, or contains
  `+` or `#`, and a `to` that matches any device's friendly name or IEEE address (its own
  included), with `friendly_name '<to>' is already in use` for the last. An unknown `from` is
  refused with `Device '<from>' does not exist`. On success it publishes an empty retained
  message to the old state topic and the old availability topic, republishes `bridge/devices`,
  then the state and availability under the new name, and answers
  `{"data": {"from", "to", "homeassistant_rename": false}, "status": "ok"}` with the request's
  `transaction`. The device keeps reporting under the new name.

## Scope

### In scope

Acceptance criteria:

1. A function in `web/src/lib/` decides whether a device is not yet set up, as under "Which
   devices are listed": a unit test covers each condition, including the coordinator, a device
   Zigbee2MQTT does not list, and the location condition in both locations modes.
2. `/admin` shows an admin the sections in the order Pair devices (while pairing is on), Set up
   devices, Edit panels, Panels without a location, Device settings, Locations
   (`web/src/routes/Admin.test.ts`).
3. The section lists the devices not yet set up, each with its reasons and its "Set up" button,
   and "Every device is set up." when there are none.
4. "Set up <label>" opens the panel with the controls each mode allows, as listed above, and
   focuses its heading; opening another device's panel closes the first.
5. The open panel stays while its device stops being listed; Done closes it, moves focus as
   above and announces "<label> is set up." when the device is no longer listed.
6. Hiding from the panel closes it, keeps the admin on `/admin`, moves focus to the section's
   heading and announces the hidden message; hiding from the device page still goes to `/` with
   its notice (`DeviceSettings` tests).
7. A device leaving the device list closes its open panel, with focus on the section's heading.
8. Criteria 3 to 7 are covered by a component test of the section.
9. The simulator: a joined device is named by its IEEE address; `zbsim ctl` finds a device by
   either name; `device/rename` succeeds and refuses as above, publishing what it says in order
   (`simulator/tests/test_sim.py`).
10. e2e, with pairing on in the e2e run: an admin opens joining from Pair devices, a simulated
    device joins, and it is listed under Set up devices as named by its address and, once
    locations are managed in zbui, with no location; the admin opens its panel, renames it and
    gives it a location, and after Done it is no longer listed and the dashboard shows it under
    its new name in that location.
11. A rename from the UI against the dev stack's simulator succeeds (#56's done-when), shown by
    criterion 10's rename.
12. ADR-0022 says "in one place" for phase 2 and records this spec's answer to its open
    decision; `docs/hardware-day.md`'s pairing steps point to Set up devices; CHANGELOG has a
    line under *Unreleased*.
13. WCAG 2.2 AA: each "Set up" button names its device, the panel's heading is announced on
    focus, the reasons are text rather than color alone, and status messages use a live region.

### Out of scope

* One form with one Save (the owner chose one place).
* A stored "adopted" flag, or dismissing a device from the list without naming or placing it;
  hiding is the way to drop an unwanted device.
* Removing a device from the panel: the device page's Remove stays where it is, one link away.
* Zigbee2MQTT network functions: ADR-0022's phase 3.
* Any API change. The list is worked out in the browser from `GET /devices` and `GET /site`.

### Deferred

None yet.

### Assumptions

* The list is worked out in the browser rather than by a new route: every field it needs is
  already in `GET /devices` and `GET /site`, and the Administration page already has both.
* A device with a label in `config/zbui.yaml` but still named by its address in Zigbee2MQTT is
  listed: the name the owner wants replaced is Zigbee2MQTT's (ADR-0016), and the label is
  zbui's alone.
* Set up devices sits second because it is what an admin does right after pairing.
* "Set up" opens a panel below the row rather than a dialog, so the device page's controls,
  which open their own forms and dialogs, are not nested inside one.
* `DeviceSettings.svelte` gains an optional callback for after a hide, defaulting to today's
  navigation home, rather than the Administration page wrapping or duplicating it.
* The e2e run enables `features.pairing` by editing its copy of the example config in
  `tests/e2e/run.sh`; no other e2e test depends on pairing being off.
* The adoption e2e test runs after `test_manage_locations_last`, which switches locations to
  zbui, so it can give the new device a location.
* No trust boundary is crossed that was not before: the section calls existing admin routes,
  and the simulator is a development and test tool. No threat model.
