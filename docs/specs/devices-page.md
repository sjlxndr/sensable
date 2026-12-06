# Spec: the Devices page

Status: implemented (PR #189).

Requested by the owner (2026-12-06): devices get a page of their own, reachable from the
navigation, because no menu led to a device's page and the Administration page had grown crowded;
and on a wide screen the navigation belongs at the top, where it stays in view, rather than after
the page's content (owner, same day). Supersedes in part [admin-page.md](admin-page.md): Pair
devices, Set up devices and Device settings move from the Administration page to this one. Bundles
issue #165, which renames the Settings page's "device" for a browser, since a "Devices" item in the
navigation makes that word ambiguous.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Admins and operators land here to learn where the device sections went.

Conflicts among the stated constraints: none found. The owner asked for a page of devices and
for the Administration page to be less crowded; moving the admin device sections serves both,
and the list serves everyone.

## Behavior

### Navigation

1. The navigation lists Home, Devices, Alerts, Settings, and Admin for a principal with the
   `admin` role; anyone else sees the first four. `navItems` in `web/src/lib/nav.ts` builds it.
2. **Where it sits.** The `<nav>` element moves into the top bar's row (`header.top .inner`),
   between the site name and the live badge, so in the document it comes before `<main>` at
   every width: the keyboard and a screen reader reach it straight after the site name, and
   "Skip to content" stays first.
   * At 900 px or wider it is drawn in that row, so it stays in view however far the page
     scrolls, as the bar is sticky; today it is drawn after the page's content there
     (`position: static` under the `min-width: 900px` rule in `App.svelte`). The site name,
     the links and the badge stay on one line: a long site name is cut short with an ellipsis
     rather than pushing the navigation onto a second line. The page scrolls focused elements
     clear of the bar (WCAG 2.4.11), for example with a `scroll-padding-top` of its height.
   * Narrower than 900 px it is a bar fixed to the bottom edge of the window, as today. It
     stays fixed from inside the sticky header only while nothing makes the header or an
     ancestor a containing block for fixed elements (`transform`, `filter`, `will-change`,
     `contain` and the like); nothing does today, and nothing may.
   * Down to 320 px wide, all five of an admin's items and the Alerts count sit in one row,
     each count on its label's line, with no item overflowing the window; each link keeps a
     target at least 44 by 44 px. Type and padding shrink on narrow screens as far as that
     needs; the values are the implementer's, and criterion 8 checks the outcome.
   * `main`'s bottom padding, which keeps content clear of the bottom bar, applies only
     narrower than 900 px.

### The page

3. `/devices`, headed "Devices" (`h1`), open to every signed-in principal. The server already
   answers any unknown non-API path with the app (`_mount_spa` in `app/src/zbui/api/app.py`),
   and `router.match('/devices/:id')` does not match `/devices`, so `App.svelte` routes
   `/devices` to `web/src/routes/Devices.svelte`.
4. For an admin, in this order:
   1. **Pair devices**, while pairing is on (`app.site.features.pairing`; `Pairing.svelte`,
      unchanged).
   2. **Set up devices** (`SetupDevices.svelte`, unchanged).
   3. **All devices**, below.
   4. **Device settings** (`DeviceSettingsSwitch.svelte`, its text as under "Text that names a
      place").

   For anyone else, All devices alone. While `app.me` is not known, the page shows its `h1`
   and All devices. The API's role checks are unchanged, so the page grants nothing the API did
   not.
5. **All devices** (`h2`): a card per device in `app.deviceList`, sorted by label as the location
   page sorts its devices (`localeCompare`), each the existing `DeviceCard`, which links to the
   device's page. The list is the visible devices: `GET /devices` leaves out hidden and removed ones
   (`Registry.visible`). Once the list has loaded (`app.devicesLoaded`) with no devices, it says "No
   devices yet."; before it has loaded, it shows no cards and no sentence.

### The Administration page

6. Loses Pair devices, Set up devices and Device settings. For an admin it shows, in order,
   Edit panels, Panels with a missing location, Features, Users (while the site reports where
   users come from, as today), Alerts, Site and Locations;
   everything else on it is as [admin-page.md](admin-page.md) and the specs after it describe.

### Text that names a place

7. Text that sends an admin to a moved section by its old place names the new one:
   * `web/src/components/DeviceSettings.svelte`: "Unhide it from Administration." (the notice
     after hiding, and the hide dialog) says "Unhide it from Devices.", and the assertion of
     the notice in `web/src/components/DeviceSettings.test.ts` changes with it.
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
     **Settings → Enable notifications**, which names the button item 8 renames, says
     **Settings → Turn on notifications in this browser**.
   * `docs/plans/configurability.md`: row O4's "Admin > Pair devices" says "Devices > Pair
     devices". The plan is a living document (`Status: planning`) that states where things are
     now, unlike implemented specs; its "The `features` section sits on the Admin page" stays,
     since Features does.
   * `tests/e2e/test_e2e.py`: `test_manage_device_settings`'s "with the editor and the admin
     sections on the Administration page" says "with the editor on the Administration page and
     Device settings on the Devices page"; `test_adopt_a_joined_device`'s "set up from the
     Administration page" says "set up from the Devices page"; and
     `test_reinterview_and_reconfigure`'s "On the Administration page the plug's row" says "On
     the Devices page the plug's row".

   Implemented specs and accepted ADRs stay as they are, as admin-page.md set out; admin-page.md
   gains a line saying this spec supersedes it in part.

### The Settings page (#165)

8. The Notifications section names the browser as a browser:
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
5. The text under "Text that names a place" is changed. Checked by two commands:

   ```bash
   grep -rnE "Unhide it from Administration|manage panels here|Admin (>|→) (Device settings|Pair|Set up)|unhide devices on the Administration|Enable notifications\*\*|Administration page" \
     web/src config/zbui.example.yaml docs/architecture.md docs/hardware-day.md docs/plans tests/e2e
   tr '\n' ' ' < docs/hardware-day.md | grep -o "Set up devices\*\* on the Administration page"
   ```

   On `main` the first prints 22 lines. After the change it prints only lines naming what stays
   on the Administration page: `describe('the Administration page'` in
   `web/src/routes/Admin.test.ts`; in `docs/architecture.md`, the D18 row and the new "edit
   panels on the Administration page and unhide devices on the Devices page"; the line of
   `DeviceSettingsSwitch.svelte` holding "on the Administration page, under Edit panels"; and in
   `tests/e2e/test_e2e.py`, the docstrings "with Locations on the Administration page" and
   `test_manage_device_settings`'s new "with the editor on the Administration page". A line
   break may split a phrase and drop one of these, never add another. The second reads
   hardware-day.md as one line, so a line break inside the phrase does not hide it; it prints
   the phrase on `main` and nothing after the change.
6. The Settings page shows the strings under item 8. `web/src/routes/Settings.test.ts` gains
   tests that render the Notifications section with Web Push supported (`pushSupport` and
   `currentSubscription` mocked per test, since the page reads support once when it opens) and
   assert the badge, the button, both status lines and the heading. Today it asserts none of
   the old strings, because it mocks Web Push as unsupported.
7. The e2e run reaches the moved sections at `/devices`: `test_manage_device_settings` follows
   Devices in the navigation to `/devices` and finds Device settings there, and its later
   unhide step opens `/devices` too; `test_adopt_a_joined_device` and
   `test_rename_that_reorders_set_up_devices_keeps_focus` open `/devices` for Pair devices and
   Set up devices, and `test_reinterview_and_reconfigure` for Set up devices.
8. Where the navigation sits, in a new e2e test signed in as an admin, on `/admin` once its
   Locations region is visible (the sections render only after `/me` arrives), and placed
   before `test_manage_alerts_last`. It takes the plug offline with `sim("offline",
   "greenhouse_plug")`, waits for the Alerts count, and brings it back online in a `finally`.
   * At 1280 by 800 the navigation is inside the `banner` landmark; the test checks that
     `document.documentElement.scrollHeight` exceeds the window's height, scrolls to the bottom,
     and expects the Devices link in the viewport.
   * At 900 by 800, with the site name's text replaced in the page by an 80-character name
     (`page.evaluate` on the `a.brand` link; the test checks layout, not the name), the
     navigation's vertical middle is within 4 px of the site name's, and the banner is no
     taller than 80 px. A wrapped row moves the navigation below the name and grows the
     banner, so either check fails on it.
   * At 390 by 844 the navigation's box touches the bottom of the window.
   * At 412 by 640 and at 320 by 640, with the count's text set to a two-digit number, the five
     links share one top edge, the last one's right edge is within the window, no label
     overflows its link (`scrollWidth` at most `clientWidth`), the Alerts count's box lies
     within the Alerts link's box, and no link is taller than 56 px. The links stretch to the
     tallest (the bar is a flex row), so a count wrapping under its label makes all of them
     about 66 px tall; the fixed bound is what catches it. 412 px stands for the common phone
     widths between 400 and 480 px, where the whole-change gate found labels overrunning their
     links, and guards the phone breakpoint; the 320 px case with a two-digit count is what
     fails on equal-width links.
   * At each width, every link's box is at least 44 by 44 px.
   * From "Skip to content", Tab reaches the site name and then Home before anything in
     `<main>`.
9. CHANGELOG has a line under *Unreleased*, and admin-page.md says it is superseded in part.
10. WCAG 2.2 AA: the page has one `h1` and each section is a region named by its heading
    (`Devices.test.ts`); every card is a link whose name includes the device's label
    (`Devices.test.ts`); the navigation marks Devices `aria-current="page"` on `/devices` and not on
    a device's page (`web/src/App.test.ts` gains this test, setting `router.path` directly as
    `web/src/components/SetupDevices.test.ts` does, since the router reads the address once, and
    putting it back to `/` afterwards, as the file's other tests draw the home banner); the
    navigation's links keep a target of at least 44 by 44 px at both placements (the e2e test in
    criterion 8).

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

* The navigation keeps today's 900 px breakpoint for its move to the top bar, the width at
  which it already stops being a fixed bottom bar.
* In the top bar the navigation sits between the site name and the live badge, so the badge
  stays at the right edge where it is today.
* That focused elements scroll clear of the wide top bar (Behavior 2) has no automated test:
  the implementation is checked once in a browser by tabbing to a control at the bottom of
  `/admin`, and the PR records the result.
* Devices comes second in the navigation, after Home, since it is the next most used place.
* Five labels at today's size need about 389 px with this host's fonts (measured at the spec
  gate), so on narrow screens the type and padding shrink rather than the labels being cut or
  replaced by icons. At 13 px type and 2 px side padding the five links fit at 320 px, but
  the count then wraps under "Alerts" unless it is kept on the label's line; the gate measured
  this, and the implementation chooses the values. 320 px is the narrowest width checked, the
  width WCAG's reflow criterion names.
* The values chosen: each link as wide as its label needs (`flex: 1 1 auto`) rather than equal
  widths; below 480 px, 13 px type, 2 px side padding and a tighter count; at 900 px or wider,
  links padded 12 px by 10 px with a 44 px minimum height, and `scroll-padding-top: 88px`,
  more than the bar's height.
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
