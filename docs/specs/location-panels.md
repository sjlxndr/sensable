# Spec: panels on locations

Status: spec, in review. Feature branch `feature/location-panels`. Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md), "Where a panel is shown" and "A
kind is an add-on; panel support is core".

## Audience

The owner, who settles the open decisions, and whoever implements and reviews the change. They
take from here where a panel lives, what it may read, how it is shown, and where the line
between core and kind runs.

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
  trivial and touch nothing outside the kind (owner, 2026-11-29).
* A kind is a folder in the source on each side, compiled into the image; there is no runtime
  loading, as ADR-0014 already holds (owner, 2026-11-29).
* The first panel built this way is the greenhouse heater: a cycles panel in `greenhouse` on
  the plug's `power`, compared with `outdoor_th`'s temperature.

## Problem

A panel today is part of a device's settings: `devices.<key>.panels` in the YAML, or the
`panels` column of `device_settings` after phase 1's switch. It is drawn on that device's page,
its main property implicitly belongs to that device, and its routes hang off the device
(`/devices/{id}/panels/{panel_id}/cycles`). A panel that is really about a place, such as the
greenhouse heater against the outdoor temperature, has no home of its own.

The cycles kind is also spread through core code: `CyclesPanel` and `CompareRef` in
`app/src/zbui/config.py`; panel validation and `plan_import` in
`app/src/zbui/device_settings.py`; `CyclesPanelIn`, `CyclesPanelOut` and the cycles response
models in `app/src/zbui/api/schemas.py`; `compare_device`, `panel_out` and the cycles routes in
`app/src/zbui/api/routes.py`; the compare references in `name_refs` in
`app/src/zbui/naming.py`; and `PANELS` in `web/src/lib/panels.ts`, with the editor fields in
`web/src/components/DeviceSettings.svelte`. Adding a second kind would mean editing all of them.

What this touches, beyond those: `Entry.panels` and `holds_setting` in `device_settings.py`;
`save_device_settings` and `load_device_settings` in `app/src/zbui/storage/repo.py`; the
`device_settings` table in `app/src/zbui/storage/tables.py`; `Locations.delete` in
`app/src/zbui/layout.py`; `device_out` and `DeviceOut`; `web/src/routes/Device.svelte`,
`Dashboard.svelte`, `web/src/App.svelte`, `web/src/components/Cycles.svelte`,
`DeviceSettingsSwitch.svelte`, `web/src/lib/types.ts` and `deviceSettings.ts`; and
`app/tests/test_cycles.py`, `test_device_settings.py`, `test_rename.py` and
`test_manage_device_settings` in `tests/e2e/test_e2e.py`.

## Behavior

### Core and kinds

The **core** is the panel code outside any kind's folder: `app/src/zbui/panels/` and
`web/src/panels/`. It owns:

* the panel record's common fields: `kind`, `id`, `location`, `title`;
* storage in both modes, order within a location, and the switch's copy;
* the routes every panel shares (list, read, summary, add, change, remove, order);
* availability: which devices a panel reads, and whether each is visible;
* the location page, the dashboard summary slot, and the editor shell (location, title, kind,
  save, move, remove).

A **kind** is a folder on each side: `app/src/zbui/panels/kinds/<kind>/` and
`web/src/panels/kinds/<kind>/`, where `<kind>` is the kind's name. The backend folder's
`__init__.py` exports `KIND`, an object holding:

* `name`, matching the folder;
* `settings`: a Pydantic model of the kind's own settings, plain data, unknown fields refused;
* `check(settings, registry)`: validation against devices' reported properties, raising with
  the field it refuses;
* `reads(settings)`: every device reference in the settings, each a path (`compare.device`),
  the reference as written, and whether the panel can be drawn without it;
* `router`: an `APIRouter` of the kind's own data routes, mounted by the core under
  `/panels/{id}/`;
* `summary(panel, now)`: the kind's summary, a model with its own fields.

The web folder holds `index.ts`, exporting `Full` (the panel in full), `Summary` (the dashboard
line) and `Fields` (the kind's fields inside the editor shell), each a Svelte component, and
its TypeScript settings and summary types.

**Discovery.** The core finds kinds by folder; there is no registry to edit. The backend lists
the packages under `zbui.panels.kinds` at start (`pkgutil.iter_modules`) and imports each; the
web build collects `web/src/panels/kinds/*/index.ts` with Vite's `import.meta.glob`. Adding a
kind is adding its two folders; removing one is deleting them. A backend kind with no web
folder, or the reverse, fails the build or start with a message naming the kind. Nothing
outside a kind's folder imports from it by name.

The image is built from the repository (`context: .` in `compose.yaml`), so a kind is part of
the source that builds it: copied in, or in a fork. A symlink to a folder outside the
repository is not followed by the image build.

### A panel

In `config/zbui.yaml` a panel is its common fields plus the kind's `settings`:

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

The cycles kind's settings gain `device`: a detached panel names the device it tracks. Its
data is not stored; cycles are derived on each request from the readings zbui already keeps,
as today, so a panel added today covers past readings.

`config/zbui.schema.json` is generated from the kinds found, so editor completion covers every
kind's settings.

### Source

The `device_settings.source` row of phase 1 says where panels come from. In config mode they
come from the top-level `panels:` list, in order. In database mode they come from a new
`panels` table: `id` (primary key), `kind`, `location_id`, `position` within its location,
`title`, and `settings` as JSON, with each device reference `reads` names stored as an IEEE
address.

A `Panels` reader in `app/src/zbui/panels/` answers: every panel in order, the panels of one
location in order, and one panel by id. In database mode it answers from an in-memory copy of
the table, replaced only after a committed write, as `DeviceSettings` is.

### A removed kind

A stored panel whose `kind` is not found is listed with `installed: false` and no settings.
Its summary and data routes answer 404, the UI shows "This panel kind is not installed", and
an admin can delete it. Nothing else changes. A config panel of a kind not found fails load,
as any unknown value in the file does.

### What a panel may read

A device reference is **available** when it resolves to a device in Zigbee2MQTT's device list
(`in_catalog`) that is not hidden. A panel with an unavailable reference it cannot be drawn
without is listed with `available: false`; its summary and data routes answer 404, and the UI
says the device is unavailable. An unavailable reference the panel can be drawn without, such
as cycles' compare, is left out of what the panel answers, as `compare_device` does today. So a
hidden device's data never leaves through a panel.

A panel is shown only on a location that exists in the layout in effect (ADR-0017's `Layout`).
A config panel naming a location the layout does not hold, which can happen once locations are
managed in zbui, is shown nowhere, and the app logs an error at start, as for an alert rule.

### API

Core viewer routes:

* `GET /panels?location=<id>` lists panels in order, all of them or one location's, each
  `{kind, id, location_id, title, installed, available, settings}`, with `settings` as the
  kind answers it (device references as IEEE addresses, unavailable optional ones left out).
* `GET /panels/{id}` answers one.
* `GET /panels/{id}/summary` answers `{kind, ...}` with the kind's summary fields.

Core admin routes, database mode only, else 409 naming the switch:

* `POST /panels` with `{kind, location_id, title, settings}` adds a panel at the end of its
  location and answers 201 with the panel.
* `PUT /panels/{id}` replaces `location_id`, `title` and `settings`, keeping `id` and `kind`.
  A changed `location_id` moves it to the end of the new location.
* `DELETE /panels/{id}` answers 204, for any panel including an uninstalled kind's.
* `PUT /locations/{id}/panel-order` with `{ids}` orders that location's panels.

Before any kind route runs, the core resolves the panel, answers 404 when it is unknown, of
another kind, uninstalled or unavailable, and hands the kind the resolved panel. A kind route
cannot skip that check.

Cycles kind routes, under `/panels/{id}/`: `cycles` and `cycles/daily`, answering what
`/devices/{id}/panels/{panel_id}/cycles` and `.../daily` answer today, for the panel's device.

The cycles summary is `{kind: "cycles", on, since, today_starts, today_on_seconds}`: whether
the device's latest reading in the last 7 days counts as on (null when it has none), when the
current on or off period started (null when it has not changed in the last 7 days), and
today's times on and total time on in `site.timezone`.

The `/devices/{id}/panels...` routes, `/devices/{id}/panel-order` and `DeviceOut.panels` are
removed.

### Switch

Phase 1's switch copies `panels:` along with hidden and stale-after, and its preview counts
copied panels. Each reference `reads` names is resolved to an IEEE address: an unresolved one
the panel needs leaves the panel uncopied, listed in `unresolved` as `panels.<id>.<path>`; an
unresolved optional one is dropped and listed in `unresolved_compare`, as today. A panel naming
a location the layout does not hold, or one the edit routes would refuse, is in `invalid`, and
the switch refuses while `invalid` is not empty.

### Locations

A location that holds panels cannot be deleted: 409 "location has panels; move or delete them
first", as for child locations.

### Pages

* **Location page**, `/locations/{id}`: the location's name as the heading; a time range group
  (24 h, 7 days, 30 days, 1 year, as on the device page) handed to every panel; its panels in
  order, each drawn by its kind's `Full`; then its devices as cards. An admin in database mode
  also sees the editor shell here, with the kind's `Fields` inside it. An unknown location
  shows "Location not found".
* **Dashboard**: each location heading links to its page. Above the device cards, each panel
  of that location shows its kind's `Summary`, a one-line link to the panel on the location
  page. A location with panels and no devices is shown too.
* **Device page**: no panels section; its time range group serves the history charts only.

## Scope

### In scope

1. **Core and kind split.** The cycles kind lives entirely in
   `app/src/zbui/panels/kinds/cycles/` and `web/src/panels/kinds/cycles/`. A source test
   asserts that no module outside a kind's folder imports from it by name, and that core code
   holds no `"cycles"` literal; it is a source test because the property is textual.
2. **A kind plugs in.** A test adds a throwaway kind as a folder under `zbui.panels.kinds`
   (made by the test in a temporary package path), with its own settings, check, reads, route
   and summary, and drives it through config load, the switch, every core route and its own
   route, with no change to core code. A vitest test does the same for discovery on the web
   side.
3. **A kind comes out.** A test stores a panel of the throwaway kind, removes the folder,
   restarts the reader, and sees it listed with `installed: false`, its summary and data routes
   404, and its delete 204.
4. **Mismatched halves.** A backend kind with no web folder, or the reverse, fails with a
   message naming the kind (a build check over both folder lists).
5. **Config.** `panels:` is a top-level list as in "A panel", its `settings` validated by the
   kind. Load refuses a duplicate panel id, a kind not found, a `location` that is not a config
   location id, invalid settings, and a `devices.<key>.panels` key (removed). A missing `id` is
   a slug of the title.
6. **Reader.** `Panels` answers in both modes as in "Source"; nothing else reads panel
   settings.
7. **Storage.** Migration `0005_panels` creates `panels` and drops `device_settings.panels`.
   The switch fills it; each edit commits before the reader changes.
8. **List and read.** `GET /panels`, with and without `location`, and `GET /panels/{id}`
   answer as in "API", with `available` and optional references as in "What a panel may read".
9. **Kind routes.** The cycles routes answer as the device routes do today for the panel's
   device. They and the summary answer 404 for an unknown panel, an unavailable panel, an
   uninstalled kind, or a panel of another kind.
10. **Cycles summary.** As in "API": `on` from the latest reading in the last 7 days, `since`
    from the start of the current period, and today's counts in `site.timezone`.
11. **Add, change, remove, order.** The core admin routes, each refused in config mode.
12. **Validation.** Each refusal is 422 naming the field. Core: `title` as phase 1's criterion
    12; `location_id` a location in the layout; `kind` found; at most 20 panels in a location;
    an order list that is not every panel of the location exactly once; `kind` changed on
    `PUT`. Cycles: `device` an available device; `property` a numeric or binary property of it;
    `above` finite; `compare` as phase 1's criterion 12.
13. **Switch.** Copies, reports and refuses as in "Switch".
14. **Location delete.** Refused while the location holds panels.
15. **Rename.** `name_refs` reports the references `reads` names in config panels, in config
    mode, and none in database mode.
16. **Audit.** `panel.create`, `panel.update`, `panel.delete` and `panel.order`, as phase 1's
    actions were.
17. **Refusals.** Each has a test: a viewer or operator on an admin route, 403; a write
    without the CSRF header, 403; an unknown panel or location, 404; config mode, 409; every
    rule in criterion 12, 422; an unknown field in any body or in `settings`, 422.
18. **Removed.** The device panel routes and `DeviceOut.panels` are absent from the OpenAPI
    document and answer 404.
19. **Location page** as in "Pages", with the time range applying to every panel on it.
20. **Dashboard** as in "Pages". The cycles summary line reads, for example, "Heater: on now,
    since 14:02 · 4 times today, 2 h 10 m", "Heater: off since 13:40 · 4 times today,
    2 h 10 m", "Heater: no recent reading", or "Heater: device unavailable"; an uninstalled
    kind's reads "Heater: panel kind not installed".
21. **Device page** shows no panels.
22. **Accessibility.** WCAG 2.2 AA as CONTRIBUTING.md asks, and as phase 1's criterion 21 sets
    for the editor; the location page has one `h1`, each panel a heading, and the dashboard
    summaries are links named by their text.
23. **e2e.** `test_manage_device_settings` becomes: switch; open the greenhouse from the
    dashboard and see the Heater panel; see its summary above the greenhouse cards; add a
    second panel, move it, remove it; see that the plug's device page has no panels; hide and
    unhide the plug as now.
24. **Docs.** `config/zbui.example.yaml` moves the Heater panel to `panels:`;
    `docs/specs/panels.md` describes the core and kind interface as built, including how to add
    and remove a kind; `docs/specs/heater-cycles.md`, `docs/specs/device-settings.md`,
    `docs/architecture.md` and `CHANGELOG.md` say where panels live now; AGENTS.md's layout
    table names the two kinds folders; `docs/api/openapi.json` and `config/zbui.schema.json`
    are regenerated; the new `app/tests/test_panels.py` joins the storage tests in CI's
    `storage-postgres` job and in AGENTS.md.

### Out of scope

* A second real panel kind (#18), beyond the throwaway one in criterion 2's test.
* Kinds installed separately, loaded at runtime, or kept outside the repository and linked in
  (ADR-0014, "Externally loaded plugins").
* Showing a panel on the device pages it reads.
* Changing the default order, panels before devices.
* Panels on the "Other devices" group, which is not a location.
* Per-user panels.

### Deferred

Nothing yet.

### Assumptions

* Kinds are found by folder rather than listed in a registry file, so adding or removing one
  touches only its folders.
* A panel id is unique across the site, not per location, so a panel keeps its URL when it
  moves location.
* A config panel's `id` defaults to a slug of its title, since two panels defaulting to the kind
  would collide.
* A kind's settings sit under `settings`, in the file and in the API, so the core never reads
  a kind's fields; this is one level deeper in the YAML than today.
* A panel's `kind` cannot change on `PUT`; changing kind is remove and add.
* A panel whose device is unavailable, or whose kind is not installed, stays listed and
  flagged rather than disappearing, so an admin can see and fix it.
* The cycles summary looks back 7 days: a device with no reading in that time reads as
  unknown, and one unchanged for longer reads as on or off with no "since".
* Removing `devices.<key>.panels` without a compatibility path is safe: neither the owner's
  config nor database holds panels.
* One time range per location page, as on the device page, rather than one per panel.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, ids, kinds, property
names, numbers, device references), and path and query parameters from signed-in viewers.
Phase 1 covers the same boundary; this moves it to new routes and splits validation between
the core and each kind. Kind code is source in the repository, reviewed like any other; no
code arrives from outside it.

**What must be refused**, each an acceptance criterion with its test (criteria 12 and 17): a
non-admin write; a write without the CSRF header; a write in config mode; a kind not found; a
body naming a hidden, unknown or outside device, an unknown location, or a property of the
wrong type; more than 20 panels in a location; an unknown field at either level. A hidden
device's data must not leave through any panel route or summary (criteria 8 and 9); the core
resolves the panel and its availability before a kind route runs, so a kind cannot skip that
check. Titles are stored and shown verbatim, never as markup.
