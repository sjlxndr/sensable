# Spec: panel kinds and designation types as add-on folders

Status: spec, in review (issue #76). Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md) ("A kind is an add-on; panel
support is core") and moves what [chart-panel.md](chart-panel.md) built into that shape.

## Audience

The owner, who settles the decisions below, and whoever builds the change, who takes the
contracts and the acceptance criteria from here. Whoever later adds a panel kind or a
designation type reads "Contracts" to learn what a folder must hold.

## Decisions so far

1. **A kind is an add-on; panel support is core** (owner, 2026-11-29; ADR-0014). A kind is one
   backend folder and one web folder, found without a registry file to edit. Adding a kind is
   adding its folders; removing it is deleting them. Core code never names a kind. Kinds are
   compiled into the image; nothing is loaded at runtime.
2. **Designation types are add-ons the same way** (owner, 2026-11-29; chart-panel.md decision 5
   and the comment on #76).
3. **A kind's tests live in its folders** (owner, 2026-11-29). Core tests use a throwaway kind
   and a throwaway designation type, never an installed one, so deleting a kind's folders leaves
   the suite green, and a check in the local suite proves it.

## Where these conflict with what exists

- The chart kind and the `powered_appliance` type are named throughout core code today:
  `app/src/zbui/config.py` (`ChartPanel`, `PoweredAppliance`), `panels.py` (`Chart`, `Line`,
  `Shade`), `device_settings.py` (`ChartRules`, `_settings`, the switch's panel loop),
  `naming.py` (`name_refs`), `api/schemas.py`, `api/routes.py` (`panel_out`, `panel_chart`),
  `cycles.py` and the running-period queries in `storage/repo.py`; on the web side
  `lib/types.ts`, `lib/panels.ts`, `lib/locationPanels.ts`, `lib/deviceSettings.ts`,
  `lib/chartPanel.ts`, `components/PanelEditor.svelte`, `UnplacedPanels.svelte`,
  `DeviceSettings.svelte`, `ChartPanel.svelte`, `routes/Device.svelte` and the panel colors in
  `app.css`. Decision 1 moves all of it.
- Core tests use the chart kind or the powered-appliance type as their example:
  `app/tests/test_panels.py`, `test_device_settings.py`, `test_rename.py` and `test_cycles.py`;
  `web/src/components/PanelEditor.test.ts`, `UnplacedPanels.test.ts`, `DeviceSettings.test.ts`,
  `web/src/lib/locationPanels.test.ts`, `deviceSettings.test.ts`, `state.test.ts` and
  `web/src/routes/Device.test.ts`. Decision 3 moves what tests a kind into its folder and
  replaces the kind with a throwaway one where a core test only needs an example.
- `.github/local-suite` and AGENTS.md list storage test files by name; tests in a kind folder
  must run on PostgreSQL and TimescaleDB too, without core naming the kind.
- `config/zbui.example.yaml`, which `tests/e2e/run.sh` and `proxy.sh` copy, names the chart
  kind and the designation type. It is site content, not core code: deleting a kind means
  removing its panels from it, as from any site's config. The removal check leaves out the
  tests that read it.
- A stored panel of a kind that is no longer installed cannot be read today: `panel_of_row`
  validates every row against the installed kinds, so startup would fail. This change lists it
  instead (see "A kind that is not installed").
- `DeviceSettingsSwitch.svelte` still says panels are copied "without their compare series", a
  cycles leftover; core copy cannot name a kind's settings, so it becomes generic.

## Problem

The chart kind and the powered-appliance type sit in the core, so a second kind (#18) would
edit a dozen core files, and removing one would too. ADR-0014's promise, that adding or
removing a kind is adding or deleting its folders, is not true yet, and nothing would show if
it stopped being true.

## Behavior

Everything a viewer, admin or operator sees stays as [chart-panel.md](chart-panel.md) and
[location-panels.md](location-panels.md) describe it, with the same routes, request and
response bodies, refusal texts and pages, except where this section says otherwise.

### Where a kind lives

| Side | Panel kind | Designation type |
|---|---|---|
| Backend | `app/src/zbui/panels/kinds/<kind>/` | `app/src/zbui/designations/types/<type>/` |
| Web | `web/src/panels/kinds/<kind>/` | `web/src/designations/types/<type>/` |

The folder name is the kind's `kind` value (`chart`) or the type's (`powered_appliance`). A
folder holds the kind's code, its tests, and anything else only it uses: the chart's colors,
its running-period queries, its editor fields. The backend finds kinds with `pkgutil` over the
`kinds` package and the web with `import.meta.glob('./kinds/*/index.ts', { eager: true })`;
the same for types. The set of folders found is the registry.

### Contracts

#### Backend panel kind

`app/src/zbui/panels/kinds/<kind>/__init__.py` exports `KIND`, a `PanelKind` (defined in
`app/src/zbui/panels/kind.py`) with:

- `kind`: the discriminator value.
- `Settings`: the settings model, as the config file and the database hold it.
- `SettingsIn` and `SettingsOut`: the API's write and read shapes of `settings`.
- `resolve(ctx, settings) -> view`: what each entry resolves to and whether it is available;
  `view.available` is the panel's availability.
- `out(ctx, view, admin) -> SettingsOut`: the read shape; unavailable entries only for admins.
- `write(ctx, raw, old) -> Settings`: validates a `POST` (`old` None) or `PUT` body's
  `settings`, keeping entries equal to ones `old` holds; raises `ValueError` whose message
  starts with the path below `settings` (`lines.1.device: ...`). Core prefixes `settings.`.
- `copy(ctx, settings, at) -> Copied`: the switch's import of a config panel, given the panel's
  path `at` (`panels.<id>`): the settings with references resolved to IEEE addresses, and the
  `unresolved`, `unresolved_optional` and `invalid` entries it adds, with full paths; settings
  None when the panel is not copied.
- `refs(settings) -> list[tuple[str, str]]`: `(path below settings, device reference)` pairs,
  for the rename warning (`name_refs`).
- `router`: a FastAPI `APIRouter` whose paths are relative to the panel. Core mounts it at
  `/api/v1/panels/{panel_id}`, adds the viewer dependency, and resolves the panel first:
  404 "panel not found" for an unknown id or a panel of another kind, before the kind's route
  runs. A route reads the panel through `this_panel` from `zbui.panels.kind`.

`PanelContext`, handed to every call, holds: `storage`, `registry`, `settings` (the device
settings reader, with `of(dev)` and `hidden(dev)`), `visible(dev)`, `designations` (the installed
types, with `of(dev)` answering the device's designation or None), `stale_default`
(`cfg.alerts.defaults.stale_after`), `timezone`, and `now()`. A kind imports from core only
`zbui.panels.kind`, `zbui.designations.kind`, `zbui.api.deps` (new: `svc`, `principal`,
`require`, `Viewer`, `Admin` and `query_window` move there from `api/routes.py`),
`zbui.api.problems` (`ApiError`), `zbui.text`, `zbui.registry`, `zbui.storage.repo` (`utcnow`,
`Storage`) and `zbui.storage.tables` (`readings`).

#### Backend designation type

`app/src/zbui/designations/types/<type>/__init__.py` exports `TYPE`, a `DesignationType`
(`app/src/zbui/designations/kind.py`) with:

- `kind`, `Model` (config, database and API read shape; every type has `kind` and `name`), and
  `ModelIn` (the API write shape).
- `check(dev, raw) -> Model`: validates a `PATCH` body's `designation` against the device;
  raises `ValueError` with the field path (`designation.property: ...`).
- `check_config(dev, model) -> list[str]`: the switch's refusals for a config designation,
  paths below `designation`.
- `periods(ctx, dev, model, start, end, now, stale) -> list[(start, end, ongoing)]`: running
  periods in the window, as chart-panel.md "Running periods" defines them.

A designation's `name` and `periods` are all a panel kind may use of it.

#### Web panel kind

`web/src/panels/kinds/<kind>/index.ts` default-exports a `PanelKind` (`web/src/panels/kind.ts`):

- `kind` and `label` (the editor's kind option, `Chart`).
- `Full`: the component a location draws, props `{ panel: ShownPanel; hours: number }`.
- `Fields`: the editor's kind-specific fields, props `{ settings: <bindable working settings>;
  adding: boolean }`; core renders title, location, kind, save and the error banner around it.
- `empty()`: working settings for a new panel; `edit(settings)`: working settings from a
  panel's `settings`; `write(working)`: the request body's `settings`.

A 422 naming a `settings.*` path shows in the form's one error banner, as today.

#### Web designation type

`web/src/designations/types/<type>/index.ts` default-exports a `DesignationType`
(`web/src/designations/kind.ts`): `kind`, `label` (`Powered appliance`), `Fields` (props
`{ device; value: <bindable working designation> }`), `empty(device)`, `edit(designation)`,
`write(working)`, and `describe(device, designation, tempUnit)`, the text of the device page's
"Appliance" row.

### A kind that is not installed

- **A stored panel of a kind not installed** (database mode) is kept as stored and listed:
  `GET /panels` answers it with `installed: false`, `available: false` and `settings: null`, to
  admins as well. Its location shows "This panel's kind, `<kind>`, is not installed." An admin
  can remove it and reorder it; `PUT /panels/{id}` answers 409 "panel kind `<kind>` is not
  installed". Every installed panel answers `installed: true`.
- **A config panel of a kind not installed** fails config validation at startup, as an unknown
  kind does today.
- **A stored designation of a type not installed** is kept and answered as `designation: null`;
  a chart shading that device lists it unavailable. A `PATCH` that sets or removes the
  designation replaces it.
- **A config designation of a type not installed** fails config validation.

### Config and API schemas

`SiteConfig` is built by `site_config_model(kinds, types)`: `panels` is a discriminated union on
`kind` over the kinds' `Settings`, and `devices.<key>.designation` over the types' `Model`.
`zbui.config.SiteConfig` is that function's result for the discovered kinds and types, and
`config/zbui.schema.json` is generated from it. `create_app` takes `kinds` and `types`, by
default the discovered ones, so a test passes its own. `PanelIn`, `PanelPutIn` and
`DeviceSettingsIn` are built the same way. `PanelOut.kind` becomes a string, since a panel of a
kind not installed is listed, and `PanelOut` gains `installed`.

`docs/api/openapi.json` and `config/zbui.schema.json` are regenerated; the PR lists every
difference from `main`, and each traces to this spec.

### Tests and checks

- Each kind's and type's tests sit in its folders: backend in `tests/` inside the folder
  (`test_*.py`), web beside the code (`*.test.ts`). `app/pyproject.toml`'s `testpaths` adds
  `src/zbui/panels/kinds` and `src/zbui/designations/types`, and the core fixtures in
  `app/tests/conftest.py` reach them as a pytest plugin. `.dockerignore` keeps the backend tests
  out of the app image.
- The storage legs in `.github/local-suite` run the two kind directories as well as the listed
  core files, so a kind's storage tests run on PostgreSQL and TimescaleDB with no file named.
- Core tests use `probe`, a throwaway panel kind, and `probe_type`, a throwaway designation type,
  under `app/tests/kinds/` and in the web core tests' own fixtures.
- `.github/kind-removal` copies the tracked tree to a temporary directory, deletes every panel
  kind and designation type folder on both sides, and runs the app's pytest, vitest,
  `svelte-check` and the web build. It leaves out the tests that compare against files naming
  installed kinds: `test_example_config_is_valid`, the `test_setup.py` tests that copy the
  example config, `test_openapi_in_sync` and `test_json_schema_in_sync`. A test that asserts what
  the example config holds for a kind, such as
  `test_example_config_designates_the_heater_and_charts_the_greenhouse`, moves into that kind's
  folder. `.github/local-suite` runs it.

## Scope

### In scope

Acceptance criteria. Each is a test unless it says otherwise.

1. The chart kind's backend code, tests and running-period queries live in
   `app/src/zbui/panels/kinds/chart/`; the powered-appliance type's in
   `app/src/zbui/designations/types/powered_appliance/`; their web code, styles and tests in
   `web/src/panels/kinds/chart/` and `web/src/designations/types/powered_appliance/`.
   `cycles.py` and the running-period queries in `storage/repo.py` are gone from core.
2. Every behavior chart-panel.md and location-panels.md specify still holds: the moved tests
   pass unchanged in what they assert, and `make e2e` passes with `tests/e2e/test_e2e.py`
   unchanged.
3. **Discovery.** `discover` finds a kind folder written to a temporary directory and imports
   it; a folder with no `KIND` (or `TYPE`) fails loudly naming the folder. The web registry
   holds exactly the folders under `web/src/panels/kinds/` and `web/src/designations/types/`.
4. **A kind plugs in with no core change.** With `probe` and `probe_type` passed to
   `create_app`, a `probe` panel goes through `POST`, `PUT`, `GET /panels`, `GET /panels/{id}`,
   reorder, `DELETE`, its own route under `/panels/{id}/`, the switch's import of a config
   `probe` panel, and the rename warning's paths; a `probe_type` designation goes through
   `PATCH`, the device and settings responses, the switch, and a chart's shading. A `probe`
   panel's id on the chart route answers 404 "panel not found".
5. **A kind that is not installed**, as specified above: listed with `installed: false` to
   viewers and admins, removable and reorderable, `PUT` 409; config validation fails for one in
   the file; a stored designation of an uninstalled type answers null and is replaced by a
   `PATCH`. On the web, its location shows the "not installed" text and the editor offers only
   Remove and reorder for it.
6. **Both sides hold the same kinds.** A backend test compares the discovered kinds and types
   with the folder names under `web/src/panels/kinds/` and `web/src/designations/types/`.
7. **Core names no kind.** A source test (textual by nature: the property is what core files
   say) finds, in every file under `app/src/zbui`, `app/tests` and `web/src` outside the kind and
   type folders and `app/src/zbui/storage/migrations/`, no import of a kind or type folder and no
   quoted literal equal to an installed kind or type name. It fails when either is added.
8. **Removal.** `.github/kind-removal` passes, and fails when a core file imports from a kind
   folder (shown once, red then green).
9. `.github/local-suite` runs `kind-removal`, and its storage legs run the kind and type
   directories. AGENTS.md's layout table, check table and storage test list say so.
10. Docs: ADR-0014's rule records decision 3 and points its Confirmation here;
    `docs/architecture.md` describes the folders and the two registries; chart-panel.md and
    location-panels.md point here where they say #76 will move the code; CHANGELOG gains a
    line for the "not installed" listing.

### Out of scope

- A second panel kind or designation type (#18).
- Kinds loaded at runtime, installed separately, or kept outside the repository (ADR-0014).
- Mapping a 422 to the field it names in the editor.
- More than one designation per device.
- #97 (chart colors on a scheme change) and #98 (editor card spacing): behavior fixes, kept
  out of a move whose evidence is unchanged behavior.

### Deferred

Nothing yet.

### Assumptions

- The change touches no trust boundary: it moves code that handles the same data, and
  discovery reads only folders compiled into the image.
- Running periods belong to the powered-appliance type, not to core and not to the chart: a
  designation type answers its own periods, and the chart only draws them.
- A panel kind may read any installed designation's `name` and `periods`, never its other
  fields, so a second type works with the chart unchanged.
- A designation of an uninstalled type answers null rather than a placeholder; the device page
  then offers no Remove for it, and a `PATCH` still replaces or removes it.
- A stored panel of an uninstalled kind keeps its stored settings untouched, so reinstalling the
  kind brings it back as it was.
- The `--chart-grid`, `--chart-line` and `--chart-band` colors stay core, since the device
  page's chart uses them; the panel's line, shade and bar colors move with the kind.
- `lib/chart.ts` and `components/Chart.svelte` stay core: the device page's property chart
  uses them, and the kind imports their shared axis helpers.
- The editor's "(no line available)" becomes "(unavailable)", and the switch's "without their
  compare series" copy becomes generic, since core cannot name a kind's settings.
- The removal check leaves out the tests that read `config/zbui.example.yaml`, and does not run
  e2e, which copies it: the example config is site content that names installed kinds.
