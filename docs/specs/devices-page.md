# Spec: the Devices page

Status: draft.

Requested by the owner (2026-12-06): devices get a page of their own, reachable from the bottom
navigation, because no menu led to a device's page and the Administration page had grown
crowded. Supersedes in part [admin-page.md](admin-page.md): Pair devices, Set up devices and
Device settings move from the Administration page to this one. Bundles issue #165, which
renames the Settings page's "device" for a browser, since a "Devices" item in the navigation
makes that word ambiguous.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Admins and operators land here to learn where the device sections went.

Conflicts among the stated constraints: none found. The owner asked for a page of devices and
for the Administration page to be less crowded; moving the admin device sections serves both,
and the list serves everyone.

## Behavior

### Navigation

1. The bottom navigation lists Home, Devices, Alerts, Settings, and Admin for a principal with
   the `admin` role; anyone else sees the first four. `navItems` in `web/src/lib/nav.ts`
   builds it.

### The page

2. `/devices`, headed "Devices" (`h1`), open to every signed-in principal. The server already
   answers any unknown non-API path with the app (`_mount_spa` in `app/src/zbui/api/app.py`),
   and `router.match('/devices/:id')` does not match `/devices`, so `App.svelte` routes
   `/devices` to `web/src/routes/Devices.svelte`.
3. For an admin, in this order:
   1. **Pair devices**, while pairing is on (`app.site.features.pairing`; `Pairing.svelte`,
      unchanged).
   2. **Set up devices** (`SetupDevices.svelte`, unchanged).
   3. **All devices**, below.
   4. **Device settings** (`DeviceSettingsSwitch.svelte`, its text as under "Text that names a
      place").

   For anyone else, All devices alone. While `app.me` is not known, the page shows its `h1`
   and All devices. The API's role checks are unchanged, so the page grants nothing the API did
   not.
4. **All devices** (`h2`): a card per device in `app.deviceList`, sorted by label as the
   location page sorts its devices (`localeCompare`), each the existing `DeviceCard`, which
   links to the device's page. The list is the visible devices: `GET /devices` leaves out
   hidden ones (`Registry.visible`). Once the list has loaded (`app.devicesLoaded`) with no
   devices, it says "No devices yet."; before it has loaded, it shows no cards and no sentence.

### The Administration page

5. Loses Pair devices, Set up devices and Device settings. For an admin it shows, in order,
   Edit panels, Panels with a missing location, Features, Users (while the site reports where
   users come from, as today), Alerts, Site and Locations;
   everything else on it is as [admin-page.md](admin-page.md) and the specs after it describe.

### Text that names a place

6. Text that sends an admin to a moved section by its old place names the new one:
   * `web/src/components/DeviceSettings.svelte`: "Unhide it from Administration." (the notice
     after hiding, and the hide dialog) says "Unhide it from Devices."
   * `web/src/components/DeviceSettingsSwitch.svelte`: "to manage panels here, under Edit
     panels" says "to manage panels on the Administration page, under Edit panels", since the
     switch is no longer on the page that holds the panel editor.
   * `config/zbui.example.yaml`: "Admin > Device settings > Manage device settings in zbui"
     says "Devices > Device settings > ...".
   * `docs/architecture.md`: "**Admin → Device settings →**" says **Devices → Device
     settings →**, and "edit panels and unhide devices on the Administration page" says "edit
     panels on the Administration page and unhide devices on the Devices page".
   * `docs/hardware-day.md`: **Admin → Pair devices** (twice) and **Admin → Set up devices**
     (four times) say **Devices → ...**, and "under **Set up devices** on the Administration
     page" says the Devices page. **Admin → Features** and **Admin → Locations** stay.

   Implemented specs and accepted ADRs stay as they are, as admin-page.md set out; admin-page.md
   gains a line saying this spec supersedes it in part.

### The Settings page (#165)

7. The Notifications section names the browser as a browser:
   * the badge "On for this device" says "On in this browser";
   * the button "Enable notifications on this device" says "Turn on notifications in this
     browser";
   * the status "Notifications enabled on this device." says "Notifications are on in this
     browser.", and "Notifications disabled on this device." says "Notifications are off in this
     browser.";
   * the heading "Your devices" over the subscriptions says "Where you get notifications";
   * the state variable `thisDeviceEndpoint` is renamed `thisBrowserEndpoint`.

## Scope

### In scope

Acceptance criteria:

1. `navItems` returns Home, Devices, Alerts, Settings and Admin for an admin, and the first
   four for anyone else: `web/src/lib/nav.test.ts`.
2. `/devices` shows an admin Pair devices (only while pairing is on), Set up devices, All
   devices and Device settings, in that order, under the `h1` "Devices"; a viewer or operator
   sees the `h1` and All devices alone; with `app.me` unknown, the `h1` and All devices. A
   component test, `web/src/routes/Devices.test.ts`, covers the three.
3. All devices lists a card per device, sorted by label, each a link to `/devices/<id>`; says
   "No devices yet." once loaded with none; and shows neither before the list loads:
   `Devices.test.ts`.
4. The Administration page shows an admin Edit panels, Panels with a missing location,
   Features, Alerts, Site and Locations, in that order (with Users after Features where the
   site reports `users_source`), and none of the moved sections:
   `web/src/routes/Admin.test.ts`.
5. The text under "Text that names a place" is changed. Checked by a grep that finds every
   occurrence on `main` and prints nothing after the change:

   ```bash
   grep -rnE "Unhide it from Administration|manage panels here|Admin (>|→) (Device settings|Pair|Set up)|unhide devices on the Administration|^Administration page shows" \
     web/src config/zbui.example.yaml docs/architecture.md docs/hardware-day.md
   ```

   On `main` it prints fourteen lines: the thirteen occurrences above (hardware-day.md's "**Admin →
   Pair" and "**Admin → Set up" break across lines, and its "on the Administration page" is matched
   by the line that starts "Administration page shows") and the assertion of the hide notice in
   `web/src/components/DeviceSettings.test.ts`, which changes with it. 6. The Settings page shows
   the strings under item 7, and `web/src/routes/Settings.test.ts` asserts them in place of the old
   ones. 7. The e2e run reaches the moved sections at `/devices`: `test_manage_device_settings`
   follows Devices in the bottom navigation to `/devices` and finds Device settings there;
   `test_adopt_a_joined_device`, `test_rename_that_reorders_set_up_devices_keeps_focus` and the
   maintenance test that reads the plug's Set up devices row open `/devices`. 8. CHANGELOG has a
   line under *Unreleased*, and admin-page.md says it is superseded in part. 9. WCAG 2.2 AA: the
   page has one `h1`; each section is a region named by its heading; every card is a link whose name
   includes the device's label; the navigation marks Devices `aria-current="page"` on `/devices`
   only, not on a device's page.

### Out of scope

* Any API change. No route, role check or response shape changes.
* Moving any other section off the Administration page (panels, users, site, locations). The
  owner was told this is a separate decision.
* Grouping or filtering the device list (by location, type or state), and searching it.
* The device page itself, and where device settings appear on it.
* Rewriting implemented specs and accepted ADRs that name the Administration page.

### Deferred

None yet.

### Assumptions

* Devices comes second in the navigation, after Home, since it is the next most used place; on
  a phone five short labels fit the bar, as five range buttons fit (PR #187).
* Admin sections come before All devices because Pair devices is what a person standing at a
  device needs (as admin-page.md decided), and Set up devices follows from it; Device settings,
  used once per site, comes last.
* All devices is one list sorted by label rather than grouped by location, since Home and the
  location pages already group by location.
* All devices reuses `DeviceCard`, the card Home and the location page draw, so a device looks
  the same everywhere.
* With `app.me` unknown the list is shown, since every signed-in principal may see it; only the
  admin sections wait for the role.
* The navigation marks Devices current on `/devices` alone, as it marks each item by exact
  path today.
* No trust boundary is touched: the change moves existing admin UI and adds a page that reads
  data every signed-in principal already reads. There is no threat model.
