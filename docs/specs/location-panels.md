# Spec: panels on locations

Status: spec, in review. Feature branch `feature/location-panels`. Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md), "Where a panel is shown".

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
* Panel support is a core part of the app; each panel kind is an add-on. The core owns storage,
  placement, order, the editor shell, the switch and the routes every panel shares; a kind
  brings its own settings, validation, data and drawing. Adding a kind, or removing one, must be
  trivial and touch nothing outside the kind and its registration (owner, 2026-11-29).
* The first panel built this way is the greenhouse heater: a cycles panel in `greenhouse` on
  the plug's `power`, compared with `outdoor_th`'s temperature.

## Problem

A panel today is part of a device's settings: `devices.<key>.panels` in the YAML, or the
`panels` column of `device_settings` after phase 1's switch. It is drawn on that device's page,
its main property implicitly belongs to that device, and its routes hang off the device
(`/devices/{id}/panels/{panel_id}/cycles`). A panel that is really about a place, such as the
greenhouse heater against the outdoor temperature, has no home of its own.

What this touches:

* Config: `CyclesPanel`, `DeviceOverride.panels` and `SiteConfig._refs` in
  `app/src/zbui/config.py`.
* Device settings: `Entry.panels`, `holds_setting`, `plan_import` and the panel methods of
  `DeviceSettingsAdmin` in `app/src/zbui/device_settings.py`; `save_device_settings` and
  `load_device_settings` in `app/src/zbui/storage/repo.py`; the `device_settings` table in
  `app/src/zbui/storage/tables.py` and migration `0004_device_settings`.
* API: `device_out`, `compare_device`, `panel_out`, `panel_of`, the panel routes and
  `device_cycles` / `device_cycles_daily` in `app/src/zbui/api/routes.py`; `DeviceOut`,
  `CyclesPanelOut`, `CyclesPanelIn`, `PanelOrderIn` and the cycles models in
  `app/src/zbui/api/schemas.py`.
* Rename: `name_refs` in `app/src/zbui/naming.py`, which names `devices.<key>.panels.*.compare`
  references.
* Locations: `Locations.delete` in `app/src/zbui/layout.py`.
* Web: `web/src/routes/Device.svelte` (panels section and time range), `Dashboard.svelte`,
  `web/src/components/Cycles.svelte`, `DeviceSettings.svelte` (panel editor),
  `DeviceSettingsSwitch.svelte` (preview text), `web/src/lib/panels.ts`, `types.ts`,
  `deviceSettings.ts`, and `App.svelte` (routes).
* Tests: `app/tests/test_cycles.py`, `test_device_settings.py`, `test_rename.py`, and
  `test_manage_device_settings` in `tests/e2e/test_e2e.py`.

## Behavior

### A panel

A panel is a record of its own, not part of a device or a location. A cycles panel holds:

```yaml
panels:
  - kind: cycles
    id: heater                # default: a slug of the title; unique across the site
    location: greenhouse      # where it is shown
    title: Heater             # 1 to 60 characters
    device: greenhouse_plug   # friendly name or IEEE address; the device whose cycles it counts
    property: power           # a numeric or binary property of that device
    above: 50                 # a reading strictly above this counts as on; default 0
    compare:                  # optional series shown alongside
      device: outdoor_th
      property: temperature
```

`device` is new: a detached panel names the device it tracks. Its data is not stored: cycles
are derived on each request from the readings zbui already keeps for `device`, as today
(docs/specs/heater-cycles.md), so a panel added today covers past readings.

### Source

The `device_settings.source` row of phase 1 says where panels come from. In config mode they
come from the top-level `panels:` list, in order. In database mode they come from a new
`panels` table: `id` (primary key), `location_id`, `position` within its location, and the
remaining settings as JSON, with `device` and `compare.device` stored as IEEE addresses.

A `Panels` reader in `app/src/zbui/panels.py` answers: every panel in order, the panels of one
location in order, and one panel by id. In database mode it answers from an in-memory copy of
the table, replaced only after a committed write, as `DeviceSettings` is.

### What a panel may read

A panel's **device is available** when it resolves to a device in Zigbee2MQTT's device list
(`in_catalog`) that is not hidden. A panel whose device is unavailable is still listed, with
`device_id: null`; its data routes answer 404, and the UI says the device is unavailable. A
compare device that is unknown, hidden or outside the device list answers `compare: null`, as
today (`compare_device`). So a hidden device's data never leaves through a panel.

A panel is shown only on a location that exists in the layout in effect (ADR-0017's `Layout`).
A config panel naming a location the layout does not hold, which can happen once locations are
managed in zbui, is shown nowhere, and the app logs an error at start, as for an alert rule.

### API

Viewer routes:

* `GET /panels?location=<id>` lists panels in order, all of them or one location's:
  `{kind, id, location_id, title, device_id, property, above, compare}`.
* `GET /panels/{id}/cycles` and `GET /panels/{id}/cycles/daily` answer what
  `/devices/{id}/panels/{panel_id}/cycles` and `.../daily` answer today, for the panel's device.
* `GET /panels/{id}/summary` answers `{on, since, today_starts, today_on_seconds}`: whether the
  device's latest reading in the last 7 days counts as on (null when it has none), when the
  current on or off period started (null when it has not changed in the last 7 days), and
  today's times on and total time on in `site.timezone`.

Admin routes, database mode only, else 409 naming the switch:

* `POST /panels` with `{kind, location_id, title, device_id, property, above?, compare?}` adds
  a panel at the end of its location and answers 201 with the panel.
* `PUT /panels/{id}` replaces its settings with the same body and keeps its id. A changed
  `location_id` moves it to the end of the new location.
* `DELETE /panels/{id}` answers 204.
* `PUT /locations/{id}/panel-order` with `{ids}` orders that location's panels.

The `/devices/{id}/panels...` routes, `/devices/{id}/panel-order` and `DeviceOut.panels` are
removed.

### Switch

Phase 1's switch copies `panels:` along with hidden and stale-after. Its preview counts copied
panels. A panel whose `device` matches no device in the list is not copied and is listed in
`unresolved` as `panels.<id>.device`; an unusable compare is dropped and listed in
`unresolved_compare`, as today. A panel naming a location the layout does not hold, or one the
edit routes would refuse, is in `invalid`, and the switch refuses while `invalid` is not
empty.

### Locations

A location that holds panels cannot be deleted: 409 "location has panels; move or delete them
first", as for child locations.

### Pages

* **Location page**, `/locations/{id}`: the location's name as the heading; a time range group
  (24 h, 7 days, 30 days, 1 year, as on the device page) for its panels; its panels in order,
  each drawn in full as the device page draws one today; then its devices as cards. An admin
  in database mode also sees the panel editor here, moved from the device page, with a Device
  field added. An unknown location shows "Location not found".
* **Dashboard**: each location heading links to its page. Above the device cards, each panel
  of that location shows a one-line summary linking to the panel on the location page. A
  location with panels and no devices is shown too.
* **Device page**: no panels section; its time range group serves the history charts only.

## Scope

### In scope

1. **Config.** `panels:` is a top-level list of cycles panels as in "A panel". Load refuses a
   duplicate panel id, a `location` that is not a config location id, and a
   `devices.<key>.panels` key (removed). A missing `id` is a slug of the title.
2. **Reader.** `Panels` answers in both modes as in "Source"; nothing else reads panel
   settings.
3. **Storage.** Migration `0005_panels` creates `panels` and drops `device_settings.panels`. The
   switch fills it; each edit commits before the reader changes.
4. **List.** `GET /panels`, with and without `location`, answers in order, with `device_id`
   and `compare` null when unavailable.
5. **Data.** `GET /panels/{id}/cycles` and `.../daily` answer as the device routes do today for
   the panel's device. These and `.../summary` answer 404 for an unknown panel or an
   unavailable device.
6. **Summary.** `GET /panels/{id}/summary` as in "API": `on` from the latest reading in the
   last 7 days, `since` from the start of the current period, and today's `today_starts` and
   `today_on_seconds` in `site.timezone`.
7. **Add, change, remove, order.** The admin routes in "API", each refused in config mode.
8. **Validation.** Each refusal is 422 naming the field: `title` as phase 1's criterion 12;
   `location_id` a location in the layout; `device_id` an available device; `property` a
   numeric or binary property of it; `above` finite; `compare` as today; at most 20 panels in a
   location; an order list that is not every panel of the location exactly once.
9. **Switch.** Copies, reports and refuses as in "Switch".
10. **Location delete.** Refused while the location holds panels.
11. **Rename.** `name_refs` reports config panels' `device` and `compare.device` references
    in config mode, and none in database mode.
12. **Audit.** `panel.create`, `panel.update`, `panel.delete` and `panel.order`, as phase 1's
    actions were.
13. **Refusals.** Each has a test: a viewer or operator on an admin route, 403; a write without
    the CSRF header, 403; an unknown panel or location, 404; config mode, 409; every rule in
    criterion 8, 422; an unknown field in any body, 422.
14. **Removed.** The device panel routes and `DeviceOut.panels` answer 404 or are absent from
    the OpenAPI document.
15. **Location page** as in "Pages", with the time range applying to every panel on it.
16. **Dashboard** as in "Pages". The summary line reads, for example, "Heater: on now, since
    14:02 · 4 times today, 2 h 10 m", "Heater: off since 13:40 · 4 times today, 2 h 10 m",
    "Heater: no recent reading", or "Heater: device unavailable".
17. **Device page** shows no panels.
18. **Accessibility.** WCAG 2.2 AA as CONTRIBUTING.md asks, and as phase 1's criterion 21 sets
    for the editor; the location page has one `h1`, each panel a heading, and the dashboard
    summaries are links named by their text.
19. **e2e.** `test_manage_device_settings` becomes: switch; open the greenhouse from the
    dashboard and see the Heater panel; see its dashboard summary above the greenhouse cards;
    add a second panel, move it, remove it; see that the plug's device page has no panels;
    hide and unhide the plug as now.
20. **Docs.** `config/zbui.example.yaml` moves the Heater panel to `panels:`;
    `docs/specs/panels.md`, `docs/specs/heater-cycles.md`, `docs/specs/device-settings.md`,
    `docs/architecture.md` and `CHANGELOG.md` say where panels live now;
    `docs/api/openapi.json` and `config/zbui.schema.json` are regenerated; the new
    `app/tests/test_panels.py` joins the storage tests in CI's `storage-postgres` job and in
    AGENTS.md.

### Out of scope

* A second panel kind (#18), and summaries for other kinds.
* Showing a panel on the device pages it reads (a later addition, by the owner's choice).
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
* A panel whose device is unavailable stays listed, flagged, rather than disappearing, so an
  admin can see and fix it.
* The summary looks back 7 days: a device with no reading in that time reads as unknown, and
  one unchanged for longer reads as on or off with no "since".
* Removing `devices.<key>.panels` without a compatibility path is safe: neither the owner's
  config nor database holds panels.
* One time range per location page, as on the device page, rather than one per panel.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, ids, property names,
numbers), and path and query parameters from signed-in viewers. Phase 1 covers the same
boundary; this moves it to new routes.

**What must be refused**, each an acceptance criterion with its test (criteria 8 and 13): a
non-admin write; a write without the CSRF header; a write in config mode; a body naming a
hidden, unknown or outside device, an unknown location, or a property of the wrong type; more
than 20 panels in a location; an unknown field. A hidden device's data must not leave through
a panel's routes or its compare (criteria 4 and 5). Titles are stored and shown verbatim,
never as markup.
