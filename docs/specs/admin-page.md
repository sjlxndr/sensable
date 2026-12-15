# Spec: the Administration page

Status: implemented (PR #125). Phase 1 of
[ADR-0022](../adr/0022-device-administration-from-the-zbui-ui.md). Supersedes the editor's
place in [location-panels.md](location-panels.md) ("Pages" and the editor bullet under
"Assumptions"): the panel editor moves from the location page to this page.

Superseded in part by [devices-page.md](devices-page.md): Pair devices, Set up devices and Device
settings are on the Devices page, and the navigation has a Devices item and sits in the top bar
on a wide screen.

Superseded in part by [home-panels.md](home-panels.md): the "Show panels of" select starts on
"Home page", moves there when the picked location is deleted, and with no locations offers the
home page alone rather than "No locations yet."; "Panels without a location" is now "Panels
with a missing location".

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Operators land here to learn where the admin sections went.

## Behavior

### The page

* `/admin`, headed "Administration" (`h1`). The bottom navigation shows a fourth item, "Admin",
  to a principal with the `admin` role, after Settings; viewers and operators see the three
  they see today.
* For an admin, in this order (superseded: Set up devices now comes second,
  [device-adoption.md](device-adoption.md), and Features follows Device settings,
  [features-switch.md](features-switch.md)):
  1. **Pair devices**, while pairing is on (`features.pairing`, or Admin → Features once that
     area is managed in zbui, [features-switch.md](features-switch.md); `Pairing.svelte`).
  2. **Edit panels**, below.
  3. **Panels without a location** (`UnplacedPanels.svelte`, unchanged).
  4. **Device settings** (`DeviceSettingsSwitch.svelte`, its text as under "Text that names a
     place").
  5. **Locations** (`Locations.svelte`, unchanged).
  6. **Device kinds**, while device settings are managed in Sensable (`DeviceKinds.svelte`,
     [designation-kinds.md](designation-kinds.md)).
* Once `app.me` is known and lacks the `admin` role: "Administration is for admins." and none of
  the sections. While `app.me` is not known, the page shows its `h1` and nothing else. The API's
  role checks are unchanged, so the page grants nothing the API did not.

### Settings

Settings keeps Account, Display, Notifications and About, and loses the four admin sections,
which now appear only on `/admin`.

### Edit panels

The "Edit panels" card of `PanelEditor.svelte`, moved here, with one addition at its top: a
"Show panels of" select listing every location, which picks the location whose panels the
card lists, orders and adds to. Everything else in the card is as today: the list with its
up, down, Edit and Remove buttons, the add and edit form with its own Location field, the
announcements and the focus moves, except as below.

* **Start.** The select starts on the location named by `?location=<id>` when that is a known
  location, and on the first location otherwise. The query is read once, when the page opens;
  the select does not write it back.
* **Focus on arrival.** Arriving with a known `?location=` moves focus to the card's heading,
  in config mode too, once. A later reload of the site (a save, a reconnect) does not move it
  again.
* **While the form is open** the select is disabled, so the form never edits a panel the list
  no longer shows.
* **A panel saved into another location**: the select follows it to that location, the card
  announces "Saved <title> on <location>." as today, and focus moves to the panel's Edit
  button there (new: today it moves to the card's heading).
* **The picked location is deleted** (from the Locations section on the same page): the select
  moves to the first location. **The last location is deleted**: the card shows "No locations
  yet.". **A location is added while there were none**: the select appears on it.
* **View link.** Below the select, a link "View <location>" to `/locations/<id>`, so the admin
  can see the panels they saved drawn.
* **Config mode.** While device settings are read from `config/zbui.yaml`, the card shows
  "Panels are set in config/zbui.yaml until device settings are managed in zbui." and no
  select, View link, list or form.
* **No locations.** The card shows "No locations yet." and no select, View link, list or form.

### Location page

* No editor. For an admin while device settings are managed in zbui, an "Edit panels" link to
  `/admin?location=<id>` after the Devices section; nobody else sees it.
* Everything else as today.

### Text that names a place

Every piece of current text that sends an admin to a section by its old place names the new
one:

* `web/src/components/DeviceSettings.svelte`: "Unhide it from Settings." (the notice after
  hiding and the hide dialog) says Administration instead.
* `web/src/components/DeviceSettingsSwitch.svelte`: "panels on each location's page" (twice)
  says the Administration page instead.
* `config/zbui.example.yaml`: "Settings > Locations > ..." and "Settings > Device settings > ..."
  say Admin instead.
* `docs/architecture.md`: the **Settings → Locations** and **Settings → Device settings** paths,
  "edit panels on each location's page" and "unhide devices from Settings".
* `docs/hardware-day.md`: **Settings → Pair devices** (twice) and **Settings → Locations**.
  **Settings → About** and **Settings → Enable notifications** stay, since those sections stay.

Implemented specs and accepted ADRs are records of what was decided when they were written, and
stay as they are; this spec is where the current place is stated. The one exception is
location-panels.md, whose editor bullets this spec supersedes, and which says so.

## Scope

### In scope

Acceptance criteria:

1. The bottom navigation lists Home, Alerts, Settings and Admin for an admin, and Home, Alerts
   and Settings for anyone else: a unit test of the function that builds the list, and an e2e
   step in which the admin follows Admin to `/admin`.
2. `/admin` shows an admin the sections in the order under "The page", Pair devices only while
   `features.pairing` is on; a principal without `admin` sees "Administration is for admins."
   and none of them; with `app.me` unknown, only the `h1`. A component test
   (`web/src/routes/Admin.test.ts`) covers the three.
3. Settings shows no Pair devices, Panels without a location, Device settings or Locations
   section, to an admin or anyone else.
4. The location page shows no "Edit panels" card. It shows the "Edit panels" link to
   `/admin?location=<id>` to an admin while device settings are managed in zbui, and to nobody
   else. `web/src/routes/Location.test.ts` covers the three cases.
5. The "Show panels of" select lists every location in the site's order and starts as under
   "Start"; changing it lists that location's panels, in order, and the Add panel form
   defaults its Location field to it.
6. Arriving at `/admin?location=<id>` with a known id moves focus to the "Edit panels"
   heading, in config mode too, and a later site reload does not move it again; an unknown or
   absent id does not move focus.
7. The select is disabled while the add or edit form is open.
8. Saving a panel into another location moves the select to that location, announces "Saved
   <title> on <location>.", and focuses that panel's Edit button.
9. Deleting the picked location moves the select to the first location; deleting the last
   shows "No locations yet."; adding one when there were none shows the select on it.
10. "View <location>" links to the picked location's page.
11. In config mode the card shows its config sentence and no select, View link, list or form;
    with no locations, "No locations yet." and the same absences.
12. Adding, editing, reordering and removing a panel from the Administration page behave as
    location-panels.md and chart-panel.md specify for the editor, except as this spec changes
    them. `web/src/components/PanelEditor.test.ts` is rewritten for the new props and covers
    criteria 5 to 11. The e2e run: `test_manage_device_settings` drives the editor from
    `/admin` and checks the drawn panel on the location page; it reaches `/admin` by following
    Admin in the bottom navigation (criterion 1); it and `test_manage_locations_last` reach
    Device settings and Locations at `/admin` rather than `/settings`.
13. The text under "Text that names a place" is changed. Checked by a grep that finds all
    thirteen occurrences on `main` and prints nothing after the change:

    ```bash
    grep -rnE "from Settings|Settings (>|→)( (Pair|Locations|Device settings)|$)|(edit|add) panels on|^\s*location's page" \
      web/src config/zbui.example.yaml docs/architecture.md docs/hardware-day.md
    ```
14. CHANGELOG has a line under *Unreleased*, and location-panels.md's two editor bullets say
    they are superseded and link here.
15. WCAG 2.2 AA: the select has a visible label, the link text names the location, a disabled
    select is announced as disabled, and the page has one `h1`.

### Out of scope

* Adoption and Zigbee2MQTT network functions: ADR-0022's phases 2 and 3.
* The device page's own admin controls (rename, location, hidden, stale-after, designation):
  they stay on the device page until phase 2 decides where adoption sets them (it did:
  [device-adoption.md](device-adoption.md) adds them to Set up devices as well).
* Any API change. No route, role check or response shape changes.
* The `./zbui` script's Docker commands, which stay on the host (ADR-0022).
* Rewriting implemented specs and accepted ADRs that name Settings, as under "Text that names
  a place".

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
* The navigation's items come from a function in `web/src/lib/`, so the role split is a unit
  test; the e2e step checks that `App.svelte` draws them.
* `?location=` is read from `window.location.search` when the page opens, since the router's
  `path` holds the pathname only. The only link that carries it is on the location page, so
  the page is always opened fresh by it; following the select in the URL is not needed.
* The View link goes to the location page rather than to the panel's anchor: the page draws
  the location's panels first, in the order the card shows.
* Disabling the select while the form is open, rather than closing the form, keeps an admin's
  unsaved edits.
* No trust boundary is touched: the change moves existing admin UI and adds no route or data
  source. Its one new input, `?location=`, is only matched against known location ids to pick
  a select value; it is never rendered or sent to the API. There is no threat model.
