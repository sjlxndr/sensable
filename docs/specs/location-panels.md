# Spec: panels on locations

Status: implemented (PR #75). Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md), "Where a panel is shown", and
prepares the shape its rule "A kind is an add-on; panel support is core" needs (#76).

Superseded in part by [home-panels.md](home-panels.md): a panel may have no location, and is
then shown at the top of the home page; the home page draws the panels of a location that has
any in place of its device cards; and "Panels without a location" is now "Panels with a missing
location".

Superseded in part by [chart-panel.md](chart-panel.md): the `cycles` kind is replaced by
`chart`, whose settings are `lines` and `shade` rather than one `device`; a chart panel is
available when at least one of its lines is. The dashboard shows no panel summaries, and
`GET /panels/{id}/summary`, `/cycles` and `/cycles/daily` are removed in favor of
`GET /panels/{id}/chart`. Storage, placement, order, the editor shell and the switch are as
here.

## Audience

The owner, who settles the open decisions, and whoever implements and reviews the change. They
take from here where a panel lives, what it may read, and how it is shown.

## Decisions so far

* A panel that combines data from more than one device is shown on its location, not on a
  device page. An admin places it in any location, and it may read data from any visible
  device, wherever that device is (ADR-0014).
* A location panel is shown twice: in full on a new page for its location, and as a short
  summary in that location's group on the dashboard, linking to the full panel (owner,
  2026-11-29).
* By default a location's panels are shown before its devices: on the location page, the panels
  come first and the devices follow; on the dashboard, the summaries sit above the location's
  device cards (owner, 2026-11-29).
* Every panel lives on a location, including one that reads a single device; the device page
  shows no panels. One store, one editor and one set of routes (owner, 2026-11-29).
* Panels are stored as their own list, each naming its location: a top-level `panels:` list in
  `config/zbui.yaml`, and a `panels` table that replaces the `device_settings.panels` column.
  Phase 1's switch (docs/specs/device-settings.md) governs them, as it governs hidden and
  stale-after; `devices.<key>.panels` is removed (owner, 2026-11-29). No stored or configured
  panels exist to move: the owner's config holds none, and the owner's running image was built
  before phase 1, so its database has no `device_settings` table.
* A cycles panel's dashboard summary says whether it is on now and since when, and today's
  times on and total time on, for example "Heater: on now, since 14:02 · 4 times today,
  2 h 10 m" (owner, 2026-11-29).
* Panel support is a core part of the app; each panel kind is an add-on. Adding a kind, or
  removing one, must be trivial: a kind is a folder in the source on each side, found without a
  registry file to edit, and compiled into the image (owner, 2026-11-29; ADR-0014).
* The work comes in two changes (owner, 2026-11-29). This one moves panels onto locations,
  with the cycles code where it is today but with the API and storage shape kinds will need.
  The next, #76, moves the cycles kind into its folders and adds discovery, as a move under
  this change's tests ([kind-add-ons.md](kind-add-ons.md)).
* The first panel built this way is the greenhouse heater: a cycles panel in `greenhouse` on
  the plug's `power`, compared with `outdoor_th`'s temperature.

## Problem

A panel today is part of a device's settings: `devices.<key>.panels` in the YAML, or the
`panels` column of `device_settings` after phase 1's switch. It is drawn on that device's page,
its main property implicitly belongs to that device, and its routes hang off the device
(`/devices/{id}/panels/{panel_id}/cycles`). A panel that is really about a place, such as the
greenhouse heater against the outdoor temperature, has no home of its own.

What this touches: `CyclesPanel`, `CompareRef`, `DeviceOverride.panels` and `SiteConfig` in
`app/src/zbui/config.py`; `Entry.panels`, `holds_setting`, `plan_import` and the panel methods
of `DeviceSettingsAdmin` in `app/src/zbui/device_settings.py`; `save_device_settings` and
`load_device_settings` in `app/src/zbui/storage/repo.py`; the `device_settings` table in
`app/src/zbui/storage/tables.py`; `Locations` (its constructor and `delete`) in
`app/src/zbui/layout.py`; `build_services` in `app/src/zbui/api/app.py`; `name_refs` in
`app/src/zbui/naming.py`; `device_out`, `compare_device`, `panel_out`, `panel_of`, the panel
and cycles routes and the `GET /events` description in `app/src/zbui/api/routes.py`; the panel
and cycles models and `DeviceOut` in `app/src/zbui/api/schemas.py`; `web/src/App.svelte`,
`web/src/routes/Device.svelte`, `Dashboard.svelte`, `Settings.svelte`,
`web/src/components/Cycles.svelte`, `DeviceSettings.svelte`, `DeviceSettingsSwitch.svelte`,
`web/src/lib/panels.ts`, `state.svelte.ts`, `types.ts` and `deviceSettings.ts`; and
`app/tests/test_cycles.py`, `test_device_settings.py`, `test_rename.py`,
`web/src/lib/deviceSettings.test.ts` and `test_manage_device_settings` in
`tests/e2e/test_e2e.py`. Within `device_settings.py`, the `DeviceSettingsAdmin` constructor
gains `Locations` for the panel writes, `DeviceSettingsAdmin.start` changes its
ignored-config warning, and `DeviceSettings.of`, `_row` and `_entry` lose panels. New files:
`app/src/zbui/panels.py`, migration `0006_panels.py`, `app/tests/test_panels.py`, and
`web/src/routes/Location.svelte`.

## Behavior

### A panel

A panel is a record of its own: the common fields `kind`, `id`, `location` and `title`, and the
kind's own `settings`. `location` in the file is `location_id` in the API and the table. An
`id` matches the id pattern every config id uses (`_ID_RE` in `app/src/zbui/config.py`). In
`config/zbui.yaml`:

```yaml
panels:
  - kind: cycles
    id: heater                # default: a slug of the title; unique across the site
    location: greenhouse      # where it is shown
    title: Heater             # 1 to 60 characters
    settings:                 # the kind's own; for cycles, docs/specs/heater-cycles.md
      device: greenhouse_plug # friendly name or IEEE address
      property: power         # a numeric or binary property of that device
      above: 50               # a reading strictly above this counts as on; default 0
      compare:                # optional series shown alongside
        device: outdoor_th
        property: temperature
```

The cycles settings gain `device`: a detached panel names the device it tracks. Its data is
not stored; cycles are derived on each request from the readings zbui already keeps, as today,
so a panel added today covers past readings.

In the file a device reference is a friendly name or an IEEE address. In the API and the
database it is an IEEE address only, in the kind's own fields (for cycles, `settings.device`
and `settings.compare.device`); the one exception is a config-mode `settings.device` that
resolves to no device, which the API answers as written, to admins only (see "What a panel may
read").

Config load checks the shape of each panel (its fields, types and `kind`) and that ids are
unique, defaulted ones included: two panels with the same title and no `id` are refused as
duplicates. A defaulted id is the title slugged by the rule `new_id` uses, falling back to
`panel` when the slug is empty; the slug function moves out of `app/src/zbui/layout.py` to
where `config.py` can import it. It does not check a panel's devices or properties, which
needs the device list, nor its location, since the layout may come from the database; the
switch and the edit routes check those.

### Source

The `device_settings.source` row of phase 1 says where panels come from. In config mode they
come from the top-level `panels:` list, in order. In database mode they come from a new
`panels` table: `id` (primary key), `kind`, `location_id` (no foreign key, so a panel can
outlive its location), `position` within its location, `title`, and `settings` as JSON.

Panel order is location by location, in the layout's location order, then by position within
a location (file order in config mode); unplaced panels come last, by id.

A `Panels` reader in `app/src/zbui/panels.py` answers: every panel in order, the panels of one
location in order, and one panel by id. In database mode it answers from an in-memory copy of
the table, replaced only after a committed write, as `DeviceSettings` is.

In database mode, at start, a `panels:` list in the YAML logs one warning giving its count and
saying it no longer takes effect, as phase 1's criterion 5 does for device settings.

### What a panel may read

A device reference is **available** when it resolves to a device in Zigbee2MQTT's device list
(`in_catalog`) that is not hidden. This is stricter than today's cycles routes, which answer
for any known device that is not hidden (`get_device`); a panel whose device has left the list
now answers as unavailable.

On reads, a panel whose `settings.device` is unavailable is **unavailable**: it is listed with
`available: false` and, to anyone but an admin, `settings: null`, so viewers do not see a hidden
device's address or the panel's settings on it. An admin sees `settings.device` as the device's
IEEE address when it names a known device, hidden or outside the device list included, and as
written when it names none, which only a config panel can. Its summary and data routes answer
404, and the UI says the device is unavailable. An unavailable compare is left out
(`compare: null`), as `compare_device` does today. So a hidden device's data never leaves
through a panel.

On writes, every reference must be available; an unavailable one is refused (criterion 12).
Dropping an unavailable compare applies to reads and to the switch only.

### Where a panel is shown

A panel is shown on its location when that location exists in the layout in effect (ADR-0017's
`Layout`). A panel, from either source, naming a location the layout does not hold is
**unplaced**: it is shown on no location page and no dashboard group; the app logs a warning
at start naming it; and Settings lists it for admins under "Panels without a location", where
in database mode the admin can move it to a location or remove it. Its routes answer as for any
panel. This happens when the layout and the panels change separately, for example when the
file drops a location that a panel in the database names.

### API

Every route requires the viewer role at least. Viewer routes:

* `GET /panels?location=<id>` lists panels in order, all of them or one location's, each
  `{kind, id, location_id, title, available, placed, settings}`. An unknown `location` answers
  404.
* `GET /panels/{id}` answers one; 404 when unknown.
* `GET /panels/{id}/summary` answers the kind's summary, `{kind, ...}`.
* `GET /panels/{id}/cycles` and `GET /panels/{id}/cycles/daily`, for a cycles panel, answer what
  `/devices/{id}/panels/{panel_id}/cycles` and `.../daily` answer today, for the panel's device.

The summary and the cycles routes answer 404 for an unknown panel, an unavailable panel, or a
panel of another kind.

Admin routes, database mode only, else 409 naming the switch:

* `POST /panels` with `{kind, location_id, title, settings}` adds a panel at the end of its
  location and answers 201 with the panel. Its id is `new_id(title, taken, fallback="panel")`
  from `app/src/zbui/layout.py`, where `taken` is every panel id on the site (phase 1 passed
  one device's).
* `PUT /panels/{id}` with `{location_id, title, settings}` replaces them and keeps `id` and
  `kind`; a `kind` in the body is an unknown field. A changed `location_id` moves the panel to
  the end of the new location.
* `DELETE /panels/{id}` answers 204.
* `PUT /locations/{id}/panel-order` with `{ids}` orders that location's panels; an unknown
  location answers 404.

Every write takes the `Locations` lock and then `DeviceSettingsAdmin`'s lock, in that order,
and re-checks the mode inside them. After each committed write the readers answer from it
without a restart, and a `site` SSE event is published; the `GET /events` description says
`site` also follows panel changes. Each write is audited as `panel.create`, `panel.update`,
`panel.delete` or `panel.order`, with the panel id (for order, the location id) as the target
and the written fields as the detail.

The cycles summary is `{kind: "cycles", on, since, today_starts, today_on_seconds}`. `on` says
whether the device's latest reading counts as on, and is null when there is none within the
device's stale-after in effect (its own, else `alerts.defaults.stale_after`, else 7 days).
`since` is when the current on or off period started, and is null when it has not changed in
the last 7 days. `today_starts` and `today_on_seconds` are today's times on and total time on,
in `site.timezone`.

The `/devices/{id}/panels...` routes, `/devices/{id}/panel-order` and `DeviceOut.panels` are
removed.

### Switch

Phase 1's switch copies `panels:` along with hidden and stale-after, and its preview counts
copied panels. `settings.device` and `settings.compare.device` are resolved to IEEE addresses
of devices in the device list:

* An unresolved `device` leaves the panel uncopied, listed in `unresolved` as
  `panels.<id>.settings.device`. A `device` that resolves to a device the config hides is
  copied; the panel is then unavailable until the device is unhidden.
* An unresolved compare, or one the config hides, is dropped and listed in
  `unresolved_optional` as `panels.<id>.settings.compare.device`, as phase 1 treats a hidden
  compare. The key is renamed from phase 1's `unresolved_compare`, which named one kind's field.
* A panel with a field the edit routes would refuse, other than its device's availability and
  its location, is in `invalid`, as is every panel of a location id named by more than 20
  panels. The switch refuses while `invalid` is not empty.
* A panel whose location the layout does not hold is copied, and is unplaced.

The `device_settings` rows, the `panels` rows and the `device_settings.source` key are written
in one transaction, as phase 1's criterion 4 requires of the switch.

### Locations

`Locations.delete` refuses a location any panel in effect names, with 409 inside the
`Locations` lock: "location has panels; move or delete them first", or, while panels come from
the file, "config/zbui.yaml panels name this location: <ids>", as it already does for alert
rules. `Locations` is given the `Panels` reader for this.

### Storage

Migration `0006_panels` creates `panels` and drops `device_settings.panels` with
`op.batch_alter_table`, so it runs on SQLite as well as PostgreSQL and TimescaleDB. The drop
does not copy what the column holds: a database switched under phase 1 loses its stored panels.
Only development and test databases can hold any (see "Decisions so far"). Its downgrade drops
`panels` and adds the column back with a server default of `[]`, so it succeeds on a table
that holds rows.

### Pages

* **Location page**, `/locations/{id}`: the location's name as the `h1`; a time range group
  (24 h, 7 days, 30 days, 1 year, as on the device page) handed to every panel; its panels in
  order, each under its title as a heading; then its devices as cards. An unknown location
  shows "Location not found".
* **Editor**, on the location page, for an admin in database mode (superseded: the editor moved
  to the Administration page, [admin-page.md](admin-page.md)): each panel has "Edit
  <title>", "Remove <title>" (with a confirmation), "Move <title> up" and "Move <title> down"
  buttons; an Add panel button opens a form for Add and Edit alike: Title; Location; Device, a
  list of the visible devices in the device list; then the cycles fields as the device page's
  form has them today. Focus moves as phase 1's criterion 21 sets for the device page's panel
  form.
* **Dashboard**: each location heading links to its page. Above the device cards, each panel
  of that location shows a one-line summary linking to the panel on the location page. A
  location with panels and no devices is shown too, and "No devices yet" shows only when there
  are no devices and no panels. A summary reloads on a `site` event, and on a `state` event from
  a device it reads at most once every 30 s, as `Cycles.svelte` does today.
* **Device page**: no panels section; its time range group serves the history charts only.
* **Settings**: for admins, "Panels without a location", as in "Where a panel is shown".

## Scope

### In scope

1. **Config.** `panels:` is a top-level list as in "A panel". Load refuses a duplicate panel
   id, an unknown kind, a wrong shape or unknown field at either level, and a
   `devices.<key>.panels` key (removed). A missing `id` is a slug of the title.
2. **Reader.** `Panels` answers in both modes, in the order "Source" gives. The
   ignored-config warning is logged as in "Source".
3. **Storage.** As in "Storage", on all three databases. A test upgrades a database holding
   `device_settings` rows from `0005` to `0006`, downgrades it to `0005`, and sees the rows
   kept. `0006` follows `0005_derived_humidity`, which merged first.
4. **List and read.** `GET /panels`, with and without `location`, and `GET /panels/{id}`
   answer as in "API", with `available`, `placed` and `settings` as in "What a panel may read"
   and "Where a panel is shown".
5. **Cycles routes.** They answer as the device routes do today for the panel's device, and
   with the summary answer 404 as listed in "API".
6. **Cycles summary.** As in "API", including `on: null` for a device with no reading within
   its stale-after.
7. **Add, change, remove, order.** The admin routes, each refused in config mode, with the id
   rule, locking, live effect and audit in "API".
8. **Switch.** Copies, reports and refuses as in "Switch", in one transaction, copying an
   unplaced panel and a panel on a device the config hides.
9. **Location delete.** Refused as in "Locations", in both modes.
10. **Rename.** `name_refs` reports `panels.<id>.settings.device` and
    `panels.<id>.settings.compare.device` for config panels naming the device by friendly name,
    in config mode, and none in database mode.
11. **Unplaced panels.** As in "Where a panel is shown", including the start warning and the
    Settings list.
12. **Validation.** Each refusal is 422 naming the field. `title` as phase 1's criterion 12;
    `location_id` a location in the layout; `kind` known; at most 20 panels in a location; an
    order list that is not every panel of the location exactly once; `settings.device` the
    IEEE address of an available device; `settings.property` a numeric or binary property of
    it; `settings.above` finite; `settings.compare.device` the IEEE address of an available
    device and `settings.compare.property` a numeric property of it.
13. **Refusals.** Each has a test: no identity assertion, with the header verifier that
    `app/tests/conftest.py` uses, 401; a viewer or operator on an admin route,
    403; a write without the CSRF header, 403; an unknown panel, or an unknown location in a
    path or query, 404; config mode, 409; every rule in criterion 12, 422; an unknown field in
    any body or in `settings`, `kind` on `PUT` included, 422.
14. **Removed.** The device panel routes and `DeviceOut.panels` are absent from the OpenAPI
    document and answer 404.
15. **Location page and editor** as in "Pages".
16. **Dashboard** as in "Pages". The cycles summary line reads, for example, "Heater: on now,
    since 14:02 · 4 times today, 2 h 10 m"; "Heater: off since Tue 21:40 · 0 times today,
    0 m" (a `since` before today carries its weekday); "Heater: on · 1 time today, 45 m" or
    "Heater: off · 0 times today, 0 m" when `since` is null; "Heater: no recent reading"; or
    "Heater: device unavailable". "time" is singular for 1 and plural otherwise.
17. **Device page** shows no panels.
18. **Accessibility.** WCAG 2.2 AA as CONTRIBUTING.md asks, and as phase 1's criterion 21 sets
    for the editor; the location page has one `h1`, each panel a heading, and the dashboard
    summaries are links named by their text.
19. **e2e.** `test_manage_device_settings` becomes: switch; open the greenhouse from the
    dashboard and see the Heater panel; see its summary above the greenhouse cards; add a
    second panel, move it, remove it; see that the plug's device page has no panels; hide and
    unhide the plug as now.
20. **Docs.** `config/zbui.example.yaml` moves the Heater panel to `panels:`;
    `docs/specs/panels.md`, `docs/specs/heater-cycles.md`, `docs/specs/device-settings.md`,
    `docs/adr/0016-rename-devices-from-the-zbui-ui.md`,
    `docs/adr/0018-manage-site-config-from-the-zbui-ui.md`, `docs/architecture.md` and
    `CHANGELOG.md` say where panels live now; `docs/api/openapi.json` and
    `config/zbui.schema.json` are regenerated; the new `app/tests/test_panels.py` joins the
    storage tests in `.github/local-suite` and in AGENTS.md.

### Out of scope

* Moving the cycles kind into its own folders, discovery, and the tests that a kind plugs in
  and comes out: #76, [kind-add-ons.md](kind-add-ons.md).
* A second panel kind (#18).
* Kinds installed separately, loaded at runtime, or kept outside the repository and linked in
  (ADR-0014, "Externally loaded plugins").
* Showing a panel on the device pages it reads.
* Changing the default order, panels before devices.
* Panels on the "Other devices" group, which is not a location.
* Per-user panels.

### Deferred

Nothing yet.

### Assumptions

* A panel id is unique across the site, not per location, so a panel keeps its URL when it
  moves location.
* A config panel's `id` defaults to a slug of its title, since two panels defaulting to the kind
  would collide.
* A kind's settings sit under `settings`, in the file and in the API, so the common fields and
  a kind's fields never mix; this is one level deeper in the YAML than today, and the shape
  #76 needs.
* A panel's `kind` cannot change; changing kind is remove and add.
* A panel whose device is unavailable, or whose location is gone, stays listed and flagged
  rather than disappearing, so an admin can see and fix it. Viewers see no settings for an
  unavailable panel; admins do, to fix it.
* Availability follows the device list, as phase 1's compare rule already does, rather than
  any known device, so a panel's device and its compare follow one rule.
* The cycles summary's `on` uses the device's stale-after in effect, else 7 days, so a plug that
  went offline while on does not read "on now" for long.
* The switch copies a panel whose location is missing rather than refusing, because the
  layout and the panels can be switched in either order.
* Dropping `device_settings.panels` without copying it is safe: only development and test
  databases can hold panels.
* One time range per location page, as on the device page, rather than one per panel.
* The slug rule lives in `app/src/zbui/slug.py` (`slug`), used by `new_id` and by config's
  defaulted panel ids.
* A config panel's `location` must match the id pattern, though load does not check it exists.
* `GET /panels` answers a plain list, not a page.
* The summary's `since` is null whenever `on` is null; today's figures use the same
  calculation as the daily route; the 7-day fallback is `STATE_WINDOW` in
  `app/src/zbui/cycles.py`.
* The app logs one warning per unplaced panel at start, in both modes, apart from the
  ignored-config warning, which counts only `hidden` and `stale_after` now.
* Write checks run in the order mode (409), then 404, then 422: title, location, room in the
  location, `settings.device`, property, above, compare. Each 422 detail starts with the field
  path. A body that fails its shape check (an unknown or missing field, a wrong type) is 422
  before any of these, since FastAPI validates it before the route runs.
* Audit details: create `{kind, id, location_id, title, settings}`; update
  `{location_id, title, settings}`; delete none; order `{ids}`.
* The switch takes the same two locks as the panel writes. More than 20 panels naming one
  location gives one `panels.<id>.location` entry in `invalid` per panel there.
* `Locations` holds the `Panels` reader; `DeviceSettingsAdmin` reaches it through `Locations`.
* The web app loads panels once from `GET /panels`, before the site, and reloads them on the
  `site` and `catalog` events, on reconnect and after each write. A summary also refreshes on a
  state event from its device, at most every 30 seconds.
* Summary times are 24-hour English (`14:02`, `Tue 21:40`) whatever the browser's language, and
  durations are whole minutes, rounded down. Two more summary texts cover the request itself:
  "Heater: loading…" and "Heater: could not load"; a 404 reads as "device unavailable".
* "No devices yet" shows only when the dashboard has nothing at all to show; a site whose only
  panels are unplaced still shows it.
* The location page lists only the location's own devices, under a "Devices" heading, with
  "No devices in this location." when it has none. The time range group shows only when the
  location has panels, and an unavailable panel shows its title and "This panel's device is
  unavailable." The 24 h to 1 year ranges live in `web/src/lib/ranges.ts`, shared with the
  device page.
* The editor is an "Edit panels" card at the end of the location page (superseded: it moved to
  the Administration page, [admin-page.md](admin-page.md)). Removing a panel moves
  focus to the card's heading, and so does saving a panel into another location, which
  announces "Saved <title> on <location>."
* The editor's device list offers only devices with a numeric or binary property. Picking a new
  device clears the property, and drops a compare naming that same device.
* Element ids avoid the `#panel-<id>` link target: `edit-panel-<id>`, `up-panel-<id>`,
  `down-panel-<id>`, and `cycles-<id>` inside the cycles view. The router keeps a link's `#`
  part, and leaves a link to a fragment of the current page, such as the skip link, to the
  browser.
* The cycles view names its device ("On means Greenhouse outlet power above 50 W.", and in the
  overlay chart's title), since it no longer sits on that device's page.
* Settings shows "Panels without a location" to admins always, with "None." when empty; in
  database mode each listed panel has a location picker, Move and Remove.
* e2e's `test_device_page_loads_each_series_once` becomes `test_pages_load_each_series_once`,
  checking the device page and the greenhouse page separately.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, ids, kinds, property
names, numbers, device references), and path and query parameters from signed-in viewers.
Phase 1 covers the same boundary; this moves it to new routes.

**What must be refused**, each an acceptance criterion with its test (criteria 12 and 13): a
request with no identity assertion; a non-admin write; a write without the CSRF header; a
write in config mode; an unknown kind; a body naming a device that is hidden, unknown or not in
Zigbee2MQTT's device list, a location not in the layout, or a property of the wrong type; more
than 20 panels in a location; an unknown field at either level. A hidden device's data must
not leave through any panel route, summary or listing (criteria 4 and 5). Titles are stored and
shown verbatim, never as markup.
