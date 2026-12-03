# Spec: the Administration page

Status: draft. Phase 1 of
[ADR-0022](../adr/0022-device-administration-from-the-zbui-ui.md). Supersedes the editor's
place in [location-panels.md](location-panels.md) ("Pages" and the editor bullet under
"Assumptions"): the panel editor moves from the location page to this page.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Operators land here to learn where the admin sections went.

## Behavior

### The page

* `/admin`, headed "Administration" (`h1`). The bottom navigation shows a fourth item, "Admin",
  to a principal with the `admin` role, after Settings; viewers and operators see the three
  they see today.
* For an admin, in this order:
  1. **Pair devices**, while `features.pairing` is on (`Pairing.svelte`, unchanged).
  2. **Edit panels**, below.
  3. **Panels without a location** (`UnplacedPanels.svelte`, unchanged).
  4. **Device settings** (`DeviceSettingsSwitch.svelte`, unchanged).
  5. **Locations** (`Locations.svelte`, unchanged).
* For anyone else, "Administration is for admins." and none of the sections. The API's role
  checks are unchanged, so the page grants nothing the API did not.

### Settings

Settings keeps Account, Display, Notifications and About, and loses the four admin sections,
which now appear only on `/admin`.

### Edit panels

The "Edit panels" card of `PanelEditor.svelte`, moved here, with one addition at its top: a
"Show panels of" select listing every location, which picks the location whose panels the
card lists, orders and adds to. Everything else in the card is as today: the list with its
up, down, Edit and Remove buttons, the add and edit form with its own Location field, the
announcements and the focus moves.

* The select starts on the location named by `?location=<id>` when that is a known location,
  and on the first location otherwise. Arriving with a known `?location=` moves focus to the
  card's heading.
* Below the select, a link "View <location>" to `/locations/<id>`, so the admin can see the
  panels they saved drawn.
* While device settings are read from `config/zbui.yaml`, the card shows "Panels are set in
  config/zbui.yaml until device settings are managed in zbui." and no select, list or form.
* With no locations, the card shows "No locations yet." and no select, list or form.

### Location page

* No editor. For an admin while device settings are managed in zbui, an "Edit panels" link to
  `/admin?location=<id>` after the Devices section; nobody else sees it.
* Everything else as today.

## Scope

### In scope

Acceptance criteria:

1. The bottom navigation lists Home, Alerts, Settings and Admin for an admin, and Home, Alerts
   and Settings for anyone else.
2. `/admin` shows an admin the sections in the order under "The page", Pair devices only while
   `features.pairing` is on; anyone else sees "Administration is for admins." and none of them.
3. Settings shows no Pair devices, Panels without a location, Device settings or Locations
   section, to an admin or anyone else.
4. The location page shows no "Edit panels" card. It shows the "Edit panels" link to
   `/admin?location=<id>` to an admin while device settings are managed in zbui, and to nobody
   else.
5. The "Show panels of" select lists every location in the site's order and starts as under
   "Edit panels"; changing it lists that location's panels, in order, and the Add panel form
   defaults its Location field to it.
6. Arriving at `/admin?location=<id>` with a known id moves focus to the "Edit panels"
   heading, in config mode too; an unknown or absent id does not move focus.
7. "View <location>" links to the picked location's page.
8. In config mode the card shows its config sentence and no select, list or form; with no
   locations, "No locations yet." and no select, list or form.
9. Adding, editing, reordering and removing a panel from the Administration page behave as
   location-panels.md and chart-panel.md specify for the editor, checked by the e2e run.
   `test_manage_device_settings` drives the editor from `/admin` and checks the drawn panel on
   the location page; it and `test_manage_locations_last` reach Device settings and Locations
   at `/admin` rather than `/settings`.
10. `docs/hardware-day.md` and `docs/architecture.md` name **Admin** rather than **Settings**
    for Pair devices, Locations and Device settings. The specs that place an admin section on
    Settings say Administration page instead: chart-panel.md (unplaced chart panels),
    kind-add-ons.md (unplaced panels' Remove), device-settings.md (hidden devices).
    location-panels.md's editor bullets point here. CHANGELOG has a line under *Unreleased*.
11. WCAG 2.2 AA: the select has a visible label, the link text names the location, and the
    page has one `h1`.

### Out of scope

* Adoption and Zigbee2MQTT network functions: ADR-0022's phases 2 and 3.
* The device page's own admin controls (rename, location, hidden, stale-after, designation):
  they stay on the device page until phase 2 decides where adoption sets them.
* Any API change. No route, role check or response shape changes.
* The `./zbui` script's Docker commands, which stay on the host (ADR-0022).

### Deferred

None yet.

### Assumptions

* "Admin" rather than "Administration" in the bottom navigation, which has room for one short
  word per item on a phone; the page's `h1` says "Administration".
* The panel sections come before Device settings and Locations because they are used more
  often after setup; Pair devices stays first because it is what a person standing at a
  device needs.
* One editor with a location select rather than one editor per location on the page: a site
  with many locations would otherwise produce a page of identical cards.
* The select is labeled "Show panels of" rather than "Location" so it is not confused with the
  form's own Location field inside the same card.
* `PanelEditor.svelte` takes the starting location and derives the panels itself, rather than
  a wrapper passing both; it already reads `app.site` for the locations.
* The navigation's items come from a function in `web/src/lib/` so criterion 1 is a unit
  test rather than a render of `App.svelte`.
* No trust boundary is touched: the change moves existing admin UI and adds no input, route
  or data source, so there is no threat model.
