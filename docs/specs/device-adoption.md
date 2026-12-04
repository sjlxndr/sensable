# Spec: setting up devices on the Administration page

Status: implemented (PR #127). Phase 2 of
[ADR-0022](../adr/0022-device-administration-from-the-zbui-ui.md), which this spec settles "what
counts as a device not yet adopted" for. Supersedes the section order in
[admin-page.md](admin-page.md) ("The page"): Set up devices comes second. Also closes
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
* **The reused controls bring their own headings.** `RenameDevice.svelte` heads its form "Rename
  in Zigbee2MQTT" (`h3`) and `DeviceSettings.svelte` heads its part "Settings" (`h3`, with
  "Designation" as `h4`), written for the device page. The panel groups them instead (below).

## Terms

* **The device list**: what `GET /devices` returns to an admin, held in `app.devices`. It leaves
  out hidden and removed devices. The coordinator is never in it (`Registry.apply_catalog` skips
  it).
* **The Set up list**: the devices in the device list that are not yet set up, as below.

## Behavior

### Which devices are not yet set up

A device in the device list is **not yet set up** when Zigbee2MQTT lists it (`in_catalog`) and
either:

* its friendly name is still its IEEE address (`friendly_name` equals `id`), or
* it has no location while locations are managed in zbui (`locations_source` is `database`).

While locations are read from `config/zbui.yaml`, only the name counts, since a location can
only be given in that file. Nothing is stored: the Set up list follows the devices, so a device
leaves it once it is named and placed, and devices that joined before this change are on it
too.

### The "Set up devices" section

* On `/admin`, second: after Pair devices (when shown), before Edit panels. Shown to an admin
  whether or not pairing is on, since devices also join through `./zbui pair` and the
  Zigbee2MQTT frontend.
* Until the device list has loaded once since the page opened, the section shows its heading
  and nothing else.
* Then it lists the Set up list in the device list's order, each row with the device's label,
  its vendor and model when known, and why it is listed, as text: "Named by its address", "No
  location", or both. Each row has a button "Set up <label>".
* With the Set up list empty and no panel open: "Every device is set up."

### Setting one up

* "Set up <label>" opens a panel below that row: a region headed "Set up <label>" (`h3`),
  holding, for that device:
  1. its location (`DeviceLocation.svelte`), while locations are managed in zbui;
  2. its rename (`RenameDevice.svelte`);
  3. its re-interview and reconfigure (`DeviceMaintenance.svelte`), added by
     [z2m-maintenance.md](z2m-maintenance.md);
  4. its settings (`DeviceSettings.svelte`), while device settings are managed in zbui;
  5. a link "Open <label>'s page" to `/devices/<id>`;
  6. a "Done" button.

  The location, rename and settings controls behave as on the device page, each saving on its
  own, except for hiding (below), and keep their own headings: the region is what ties them to
  the device. Focus moves to the panel's heading when it opens.
* Each row owns its panel, so the controls start fresh for each device. One panel is open at a
  time: opening another closes the first, and closing a panel by either way drops any edit not
  yet saved in it, as leaving the device page does.
* **A device that leaves the Set up list while its panel is open keeps its row and panel**,
  as long as it stays in the device list and Zigbee2MQTT still lists it, until the panel
  closes, so a device that is renamed and placed does not vanish under the admin's hands. The
  row stays in the device list's order, so a rename can move it.
* **Done** closes the panel. Focus returns to the row's "Set up" button, or, when the device has
  left the Set up list, to the section's heading, and the section announces "<label> is set
  up.", with the label the device has then.
* **Hiding from the panel** stays on the Administration page. The section takes the label
  before the hide is saved; once the device leaves the device list the panel closes, focus
  moves to the section's heading, and the section announces "<label> is hidden. Unhide it under
  Device settings." On the device page, hiding is unchanged: it goes to `/` with its notice.
* **A device that leaves the device list for any other reason** (removed, or hidden from another
  tab), or that Zigbee2MQTT stops listing, closes its open panel, with focus on the section's
  heading and no announcement.

### The simulator

What Zigbee2MQTT 2.14.3 does is in ADR-0016's Context, in its list of what Zigbee2MQTT does
with `bridge/request/device/rename`; where this section goes further, it says where from.

* **Joining.** A device that joins through `zbsim ctl join <seed> <model>` is named by its IEEE
  address, as Zigbee2MQTT names it; `<seed>` only seeds that address. `zbsim ctl` commands take
  a device's friendly name or its IEEE address. The `ctl` help, the `join` docstring and the
  `./zbui sim` usage line say so.
* **`bridge/request/device/rename`**, as ADR-0016 records: `from` is a friendly name or IEEE
  address, `to` is trimmed. It refuses a `to` that is empty, starts or ends with `/`, contains a
  control character, ends with `/` and optional digits, or contains `+` or `#`, and a `to` that
  matches any simulated device's friendly name or IEEE address, its own included, with
  `friendly_name '<to>' is already in use`. An unknown `from` is refused with `Device
  '<from>' does not exist`, the wording the simulator's `device/remove` already uses.
* On success, in this order: a zero-byte retained message to the old state topic and to the old
  availability topic; `bridge/devices`; the device's state under the new name, when it has
  reported any (a device that has not yet reported has no cached state to republish); its
  availability under the new name; then the answer `{"data": {"from", "to",
  "homeassistant_rename": false}, "status": "ok"}` with the request's `transaction`
  (`homeassistant_rename` is false because the simulator has no Home Assistant integration). The
  device keeps reporting under the new name.
* The simulator's state carries no `last_seen`, so zbui takes the republished state as a fresh
  report ([republished-state.md](republished-state.md)): zbui stores its values again, the same
  values the device last reported, and counts it as seen, which moves its last-seen time and
  clears a stale alert it had.

## Scope

### In scope

Acceptance criteria:

1. A function in `web/src/lib/` decides whether a device in the device list is not yet set up,
   as under "Which devices are not yet set up": a unit test covers each condition, including a
   device Zigbee2MQTT does not list and the location condition in both locations modes.
2. `/admin` shows an admin the sections in the order Pair devices (while pairing is on), Set up
   devices, Edit panels, Panels without a location, Device settings, Locations
   (`web/src/routes/Admin.test.ts`).
3. The section shows only its heading until the device list has loaded; then it lists the Set
   up list, each row with its reasons as text and a button named "Set up <label>", or "Every
   device is set up." when it is empty.
4. "Set up <label>" opens the panel, a region named by its heading, with the controls each mode
   allows, as listed above, and focuses its heading; opening another device's panel closes the
   first.
5. The open panel stays while its device leaves the Set up list; Done closes it, moves focus as
   above, and announces "<label> is set up." when the device has left the Set up list.
6. Hiding from the panel keeps the admin on `/admin`, closes the panel, moves focus to the
   section's heading and announces the hidden message, after the panel's controls are gone.
7. A device leaving the device list otherwise, or no longer listed by Zigbee2MQTT, closes its
   open panel with focus on the section's heading.
8. A component test of the section covers criteria 3 to 7, including the heading's focus, each
   button's accessible name, and that the announcements are in the section's live region
   (`role="status"`).
9. Hiding from the device page goes to `/`, shows its notice there and focuses the main content:
   a new `DeviceSettings` test, since none covers hiding today.
10. The simulator, in `simulator/tests/test_sim.py`: a joined device is named by its IEEE
    address; `zbsim ctl` finds a device by either name; `device/rename` succeeds and refuses as
    above, publishing what it says in that order, zero-byte messages included. The existing
    join tests that look a joined device up by the name given to `join` are rewritten for the
    new naming.
11. e2e, with pairing on in the e2e run: an admin opens joining from Pair devices, a simulated
    device joins, and it is listed under Set up devices as named by its address and, with
    locations managed in zbui, with no location; the admin opens its panel, renames it and
    gives it a location, and after Done it is no longer listed and the dashboard shows it under
    its new name in that location. This is also #56's done-when: a rename from the UI against
    the simulator succeeds.
12. Docs: ADR-0022 says "in one place" for phase 2 and records this spec's answer to its open
    decision; admin-page.md's section order says it is superseded here. In
    `docs/hardware-day.md`, "Renaming still happens in the Z2M frontend.", the rename steps for
    the plug ("When it shows up in the Z2M frontend, **rename** it") and the two sensors
    ("Rename to `greenhouse_th`", "Rename to `outdoor_th`"), and the closing "set a device's
    location from its page instead" point to **Admin → Set up devices**, keeping the Z2M
    frontend as the other way to rename (renaming from zbui needs only the admin role, not
    `features.pairing`). CHANGELOG has a line under *Unreleased*.

### Out of scope

* One form with one Save (the owner chose one place).
* A stored "adopted" flag, or dismissing a device from the list without naming or placing it;
  hiding is the way to drop an unwanted device.
* Removing a device from the panel: the device page's Remove stays where it is, one link away.
* Zigbee2MQTT network functions: ADR-0022's phase 3.
* Any API change. The list is worked out in the browser from `GET /devices` and `GET /site`.

### Deferred

* A rename can reorder the device list (`Registry.visible` sorts by label), and the keyed list
  then moves the open row in the page, which a browser may answer by dropping focus from the
  control the admin used. Issue: [#128](https://github.com/sjlxndr/zbui/issues/128), fixed by
  PR #140: Set up devices focuses that control again.

### Assumptions

* The list is worked out in the browser rather than by a new route: every field it needs is
  already in `GET /devices` and `GET /site`, and the Administration page already has both.
* The app state records that the device list has loaded once, since `AppState.load` sets the
  principal and the site before the devices arrive, and an empty `app.devices` cannot tell "not
  loaded" from "none".
* A device with a label in `config/zbui.yaml` but still named by its address in Zigbee2MQTT is
  listed: the name the owner wants replaced is Zigbee2MQTT's (ADR-0016), and the label is
  zbui's alone.
* Set up devices sits second because it is what an admin does right after pairing.
* "Set up" opens a panel below the row rather than a dialog, so the device page's controls,
  which open their own forms and dialogs, are not nested inside one.
* The panel is a region named by its heading, and the reused controls keep their device-page
  headings, rather than every reused component taking a heading level.
* `DeviceSettings.svelte` gains an optional callback for after a hide, defaulting to today's
  navigation home, rather than the Administration page wrapping or duplicating it.
* The simulator sends the zero-byte messages through a raw publish beside `Simulator.pub`, which
  encodes JSON, and its test double records a zero-byte payload as such.
* The e2e run enables `features.pairing` by editing its copy of the example config in
  `tests/e2e/run.sh`; no other e2e test depends on pairing being off.
* The adoption e2e test runs after `test_manage_locations_last`, which switches locations to
  zbui, so it can give the new device a location. That test keeps its name, which other
  specs and ADR-0019 cite; its docstring says the adoption test follows it.
* No trust boundary is crossed that was not before: the section calls existing admin routes,
  and the simulator is a development and test tool. No threat model.
