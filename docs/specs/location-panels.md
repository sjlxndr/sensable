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
  trivial (owner, 2026-11-29).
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
`app/src/zbui/device_settings.py`; `app/src/zbui/cycles.py`; `CyclesPanelIn`, `CyclesPanelOut`
and the cycles response models in `app/src/zbui/api/schemas.py`; `compare_device`, `panel_out`
and the cycles routes in `app/src/zbui/api/routes.py`; the compare references in `name_refs` in
`app/src/zbui/naming.py`; and `PANELS` in `web/src/lib/panels.ts`, with the editor fields in
`web/src/components/DeviceSettings.svelte`. Adding a second kind would mean editing all of them.

What this also touches: `Entry.panels`, `holds_setting` and `DeviceSettingsAdmin` in
`device_settings.py`; `save_device_settings`, `load_device_settings` and the `# cycles` section
(`on_before`, `on_changes`, `first_off_from`) in `app/src/zbui/storage/repo.py`; the
`device_settings` table in `app/src/zbui/storage/tables.py`; `Locations.delete` in
`app/src/zbui/layout.py`; `build_services` and `create_app` in `app/src/zbui/api/app.py`;
`load_site_config` and its callers in `app/src/zbui/__main__.py` and `app/src/zbui/setup.py`;
`device_out`, `DeviceOut` and the `GET /events` description; `web/src/routes/Device.svelte`,
`Dashboard.svelte`, `Settings.svelte`, `web/src/App.svelte`, `web/src/components/Cycles.svelte`,
`DeviceSettingsSwitch.svelte`, `web/src/lib/state.svelte.ts`, `types.ts` and
`deviceSettings.ts`; and `app/tests/test_cycles.py`, `test_device_settings.py`,
`test_rename.py` and `test_manage_device_settings` in `tests/e2e/test_e2e.py`.

## Behavior

### Core and kinds

The **core** is the panel code outside any kind's folder: `app/src/zbui/panels/` and
`web/src/panels/`. It owns:

* the panel record's common fields: `kind`, `id`, `location`, `title`;
* storage in both modes, order within a location, and the switch's copy;
* the routes every panel shares (list, read, summary, add, change, remove, order);
* resolving device references and deciding whether a panel is available;
* the location page, the dashboard summary slot, and the editor shell (location, title, kind,
  save, move, remove).

A **kind** is a folder on each side: `app/src/zbui/panels/kinds/<kind>/` and
`web/src/panels/kinds/<kind>/`, where `<kind>` is the kind's name. The backend folder's
`__init__.py` exports `KIND`, an object holding:

* `name`, matching the folder;
* `settings`: a Pydantic model of the kind's own settings, plain data, unknown fields refused;
* `refs(settings)`: every device reference in the settings, each as `(path, value, required)`,
  where `path` is the dotted path within `settings` (`compare.device`) and `required` says
  whether the panel can be drawn without it;
* `resolve(settings, find)`: the settings with every reference replaced by `find(value)`, an
  IEEE address or `None`; an optional reference that comes back `None` is removed in whatever
  way the kind's settings allow (for cycles, `compare` becomes null), and the method answers
  `None` when a required one does;
* `check(settings, ctx)`: validation of resolved settings against devices' reported
  properties, raising with the field (a dotted path within `settings`) it refuses;
* `router`: an `APIRouter` of the kind's own data routes;
* `summary(panel, ctx)`: the kind's summary, a model with its own fields.

`ctx` is a `PanelContext` the core passes: the storage, the registry, the `DeviceSettings`
reader, `site.timezone`, and the request's `now`. A kind reaches nothing else.

The core mounts each kind's `router` under `/panels/{id}/` behind a dependency that resolves
the panel and answers 404 when it is unknown, of another kind, of a kind not installed, or
unavailable, then hands the route the resolved panel. A kind route cannot run without it.

The web folder holds `index.ts`, exporting `Full` (the panel in full), `Summary` (the dashboard
line) and `Fields` (the kind's fields inside the editor shell), each a Svelte component, and
its TypeScript settings and summary types.

**Discovery.** The core finds kinds by folder; there is no registry file to edit.
`discover(path)` in `app/src/zbui/panels/` imports every package in a directory and answers
their `KIND`s; `KINDS` is `discover` of `zbui/panels/kinds/` at import. The config model's
panel type, `load_site_config` and `create_app` take a kinds list, defaulting to `KINDS`; the
generated `config/zbui.schema.json` and `docs/api/openapi.json` use the default. On the web,
`collect(modules)` in `web/src/panels/index.ts` builds the map from a module record, and the
one call that feeds it is `import.meta.glob('./kinds/*/index.ts', { eager: true })`.

**Adding and removing a kind.** Adding a kind is adding its two folders and its tests, then
regenerating the two generated files (`make openapi`, `make schema`). Removing one is deleting
the same and regenerating. A kind's backend tests sit in `app/tests/kinds/test_<kind>.py`, its
web tests in its web folder. No other file changes, and nothing outside a kind's folder imports
from it by name.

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
as today, so a panel added today covers past readings. `app/src/zbui/cycles.py` moves into the
cycles kind's folder. The reading queries it uses (`on_before`, `on_changes`, `first_off_from`)
are about a threshold on any property, not about cycles, so they stay on `Storage`, under a
section renamed "threshold crossings".

In the config file a device reference is a friendly name or an IEEE address. In the API and
the database it is an IEEE address only, in the kind's own fields (for cycles, `device` and
`compare.device`).

### Source

The `device_settings.source` row of phase 1 says where panels come from. In config mode they
come from the top-level `panels:` list, in order. In database mode they come from a new
`panels` table: `id` (primary key), `kind`, `location_id`, `position` within its location,
`title`, and `settings` as JSON, as `resolve` answered it at write time.

A `Panels` reader in `app/src/zbui/panels/` answers: every panel in order, the panels of one
location in order, and one panel by id. In database mode it answers from an in-memory copy of
the table, replaced only after a committed write, as `DeviceSettings` is.

In database mode, at start, a `panels:` list in the YAML logs one warning giving its count and
saying it no longer takes effect, as phase 1's criterion 5 does for device settings.

### A removed kind

A stored panel whose `kind` is not installed is listed with `installed: false` and
`settings: null`. Its summary and data routes answer 404, the UI shows "This panel kind is not
installed", and an admin can delete it. Nothing else changes. A config panel of a kind not
installed fails load, as any unknown value in the file does.

### What a panel may read

A device reference is **available** when it resolves to a device in Zigbee2MQTT's device list
(`in_catalog`) that is not hidden. A panel whose `resolve` answers `None` is **unavailable**:
it is listed with `available: false` and, to anyone but an admin, `settings: null`, so a
hidden device's address and the panel's settings on it are not shown to viewers. Its summary
and data routes answer 404, and the UI says the device is unavailable. An optional reference
that is unavailable is left out, as `compare_device` does today. So a hidden device's data
never leaves through a panel.

### Where a panel is shown

A panel is shown on its location when that location exists in the layout in effect (ADR-0017's
`Layout`). A panel, from either source, naming a location the layout does not hold is
**unplaced**: it is shown on no location page and no dashboard group; the app logs a warning at
start naming it; and Settings lists it for admins under "Panels without a location", where in
database mode the admin can move it to a location or remove it. This happens when the layout
and the panels change separately, for example when the file drops a location that a panel in
the database names. Config load does not check a panel's `location` against the file's
locations, because the layout may come from the database.

### API

Core viewer routes:

* `GET /panels?location=<id>` lists panels in order, all of them or one location's, each
  `{kind, id, location_id, title, installed, available, placed, settings}`. An unknown
  `location` answers 404.
* `GET /panels/{id}` answers one; 404 when unknown.
* `GET /panels/{id}/summary` answers `{kind, ...}` with the kind's summary fields.

Core admin routes, database mode only, else 409 naming the switch:

* `POST /panels` with `{kind, location_id, title, settings}` adds a panel at the end of its
  location and answers 201 with the panel.
* `PUT /panels/{id}` with `{location_id, title, settings}` replaces them and keeps `id` and
  `kind`; a `kind` in the body is an unknown field. A changed `location_id` moves the panel to
  the end of the new location.
* `DELETE /panels/{id}` answers 204, for any panel including an uninstalled kind's.
* `PUT /locations/{id}/panel-order` with `{ids}` orders that location's panels; an unknown
  location answers 404.

Every write takes the `Locations` lock and then `DeviceSettingsAdmin`'s lock, in that order,
and re-checks the mode inside them; `Locations.delete` checks for panels inside the
`Locations` lock. So a panel cannot be added to a location while it is deleted. After each
committed write the readers answer from it without a restart, and a `site` SSE event is
published; the `GET /events` description says `site` also follows panel changes.

Each write is audited as `panel.create`, `panel.update`, `panel.delete` or `panel.order`, with
the panel id (for order, the location id) as the target and the written fields as the detail.

Cycles kind routes, under `/panels/{id}/`: `cycles` and `cycles/daily`, answering what
`/devices/{id}/panels/{panel_id}/cycles` and `.../daily` answer today, for the panel's device.

The cycles summary is `{kind: "cycles", on, since, today_starts, today_on_seconds}`. `on` says
whether the device's latest reading counts as on, and is null when there is none within the
device's stale-after in effect (its own, else the site default, else 7 days). `since` is when
the current on or off period started, and is null when it has not changed in the last 7 days.
`today_starts` and `today_on_seconds` are today's times on and total time on, in
`site.timezone`.

The `/devices/{id}/panels...` routes, `/devices/{id}/panel-order` and `DeviceOut.panels` are
removed.

### Switch

Phase 1's switch copies `panels:` along with hidden and stale-after, and its preview counts
copied panels. Each reference `refs` names is resolved to an IEEE address: an unresolved
required one leaves the panel uncopied, listed in `unresolved` as
`panels.<id>.settings.<path>`; an unresolved optional one is dropped and listed in
`unresolved_optional` (renamed from phase 1's `unresolved_compare`, which named a kind's field).
A panel the edit routes would refuse is in `invalid`, and the switch refuses while `invalid` is
not empty. A panel whose location the layout does not hold is copied and is unplaced.

### Storage

Migration `0005_panels` creates `panels` and drops `device_settings.panels` with
`op.batch_alter_table`, so it runs on SQLite as well as PostgreSQL and TimescaleDB. The drop
does not copy what the column holds: a database switched under phase 1 loses its stored
panels. Only development and test databases can hold any (see "Decisions so far").

### Pages

* **Location page**, `/locations/{id}`: the location's name as the `h1`; a time range group
  (24 h, 7 days, 30 days, 1 year, as on the device page) handed to every panel; its panels in
  order, each under its title as a heading and drawn by its kind's `Full`; then its devices as
  cards. An unknown location shows "Location not found".
* **Editor**, on the location page, for an admin in database mode: each panel has "Edit
  <title>", "Remove <title>" (with a confirmation), "Move <title> up" and "Move <title> down"
  buttons; an Add panel button opens the editor shell (Kind, shown only when more than one kind
  is installed; Title; Location) with the kind's `Fields` inside it, for Add and Edit alike.
  Focus moves as phase 1's criterion 21 sets for the device page's panel form.
* **Dashboard**: each location heading links to its page. Above the device cards, each panel
  of that location shows its kind's `Summary`, a one-line link to the panel on the location
  page. A location with panels and no devices is shown too, and "No devices yet" shows only
  when there are no devices and no panels. A summary reloads on a `site` event, and on a
  `state` event from a device it reads at most once every 30 s, as `Cycles.svelte` does today.
* **Device page**: no panels section; its time range group serves the history charts only.
* **Settings**: for admins, "Panels without a location", as in "Where a panel is shown".

## Scope

### In scope

1. **Core and kind split.** The cycles kind lives entirely in
   `app/src/zbui/panels/kinds/cycles/` and `web/src/panels/kinds/cycles/`. A source test
   asserts that no module outside a kind's folder imports from it by name, and that core code
   (`app/src/zbui` and `web/src` outside the kinds folders) holds no `cycles` literal; it is a
   source test because the property is textual.
2. **A kind plugs in.** `discover` over a temporary directory holding a minimal kind package
   finds it, and finds nothing once it is deleted. A test defines a throwaway kind in the test
   module, with its own settings, refs, resolve, check, route and summary, passes
   `[cycles, throwaway]` to `load_site_config` and `create_app`, and drives it through config
   load, the switch, every core route and its own route, with no change to core code. On the
   web, a vitest test passes `collect` a module record holding a throwaway kind and sees it
   used by the location page's panel list and the editor's Kind list.
3. **A kind comes out.** A test stores a panel of the throwaway kind, starts the app again with
   `[cycles]`, and sees the panel listed with `installed: false` and `settings: null`, its
   summary and data routes 404, and its delete 204.
4. **Matched halves.** A test under `app/tests/` lists both kinds folders and fails, naming the
   kind, when one side has a kind the other lacks. It runs in `make test`.
5. **Config.** `panels:` is a top-level list as in "A panel", its `settings` validated by the
   kind. Load refuses a duplicate panel id, a kind not installed, invalid settings, and a
   `devices.<key>.panels` key (removed). A missing `id` is a slug of the title.
6. **Reader.** `Panels` answers in both modes as in "Source"; nothing else reads panel
   settings. The ignored-config warning is logged as in "Source".
7. **Storage.** As in "Storage", on all three databases.
8. **List and read.** `GET /panels`, with and without `location`, and `GET /panels/{id}`
   answer as in "API", with `available`, `placed` and `settings` as in "What a panel may read"
   and "Where a panel is shown".
9. **Kind routes.** The cycles routes answer as the device routes do today for the panel's
   device. They and the summary answer 404 for an unknown panel, an unavailable panel, an
   uninstalled kind, or a panel of another kind.
10. **Cycles summary.** As in "API", including `on: null` for a device with no reading within
    its stale-after.
11. **Add, change, remove, order.** The core admin routes, each refused in config mode, with
    the locking, live effect and audit in "API".
12. **Validation.** Each refusal is 422 naming the field. Core: `title` as phase 1's criterion
    12; `location_id` a location in the layout; `kind` installed; at most 20 panels in a
    location; an order list that is not every panel of the location exactly once. Cycles:
    `device` the IEEE address of an available device; `property` a numeric or binary property
    of it; `above` finite; `compare.device` the IEEE address of an available device and
    `compare.property` a numeric property of it.
13. **Switch.** Copies, reports and refuses as in "Switch".
14. **Location delete.** Refused while the location holds panels, inside the `Locations` lock.
15. **Rename.** `name_refs` reports the references `refs` names in config panels, as
    `panels.<id>.settings.<path>`, in config mode, and none in database mode.
16. **Unplaced panels.** As in "Where a panel is shown", including the start warning and the
    Settings list.
17. **Refusals.** Each has a test: a viewer or operator on an admin route, 403; a write
    without the CSRF header, 403; an unknown panel, or an unknown location in a path or query,
    404; config mode, 409; every rule in criterion 12, 422; an unknown field in any body or in
    `settings`, `kind` on `PUT` included, 422.
18. **Removed.** The device panel routes and `DeviceOut.panels` are absent from the OpenAPI
    document and answer 404.
19. **Location page and editor** as in "Pages".
20. **Dashboard** as in "Pages". The cycles summary line reads, for example, "Heater: on now,
    since 14:02 · 4 times today, 2 h 10 m", "Heater: off since Tue 21:40 · 0 times today,
    0 m" (a `since` before today carries its weekday), "Heater: no recent reading", or
    "Heater: device unavailable"; an uninstalled kind's reads "Heater: panel kind not
    installed".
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
    `docs/adr/0018-manage-site-config-from-the-zbui-ui.md`, `docs/architecture.md` and
    `CHANGELOG.md` say where panels live now; AGENTS.md's layout table names the two kinds
    folders and how to add one; `docs/api/openapi.json` and `config/zbui.schema.json` are
    regenerated; `app/tests/test_panels.py` and `app/tests/kinds/` join the storage tests in
    CI's `storage-postgres` job and in AGENTS.md.

### Out of scope

* A second real panel kind (#18), beyond the throwaway one in criterion 2's tests.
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
  touches only its folders, its tests and the two generated files.
* The kinds list is a parameter of config loading and the app, defaulting to the discovered
  kinds, so tests can add and remove kinds without leaking into the generated-file sync tests.
* A panel id is unique across the site, not per location, so a panel keeps its URL when it
  moves location.
* A config panel's `id` defaults to a slug of its title, since two panels defaulting to the kind
  would collide.
* A kind's settings sit under `settings`, in the file and in the API, so the core never reads
  a kind's fields; this is one level deeper in the YAML than today.
* A panel's `kind` cannot change; changing kind is remove and add.
* A panel whose device is unavailable, whose kind is not installed, or whose location is gone
  stays listed and flagged rather than disappearing, so an admin can see and fix it. Viewers
  see no settings for an unavailable panel; admins do, to fix it.
* The threshold-crossing queries stay on `Storage` as general reading queries, so moving
  cycles out does not give a kind its own storage layer.
* The cycles summary's `on` uses the device's stale-after in effect, else 7 days, so a plug that
  went offline while on does not read "on now" for long.
* Dropping `device_settings.panels` without copying it is safe: only development and test
  databases can hold panels.
* One time range per location page, as on the device page, rather than one per panel.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, ids, kinds, property
names, numbers, device references), and path and query parameters from signed-in viewers.
Phase 1 covers the same boundary; this moves it to new routes and splits validation between
the core and each kind. Kind code is source in the repository, reviewed like any other; no
code arrives from outside it.

**What must be refused**, each an acceptance criterion with its test (criteria 12 and 17): a
non-admin write; a write without the CSRF header; a write in config mode; a kind not
installed; a body naming a device that is hidden, unknown or not in Zigbee2MQTT's device list,
a location not in the layout, or a property of the wrong type; more than 20 panels in a
location; an unknown field at either level. A hidden device's data must not leave through any
panel route, summary or listing (criteria 8 and 9); the core resolves the panel and its
availability before a kind route runs, so a kind cannot skip that check. Titles are stored and
shown verbatim, never as markup.
