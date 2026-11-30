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
3. **A kind's tests live in its folders** (owner, 2026-11-29). Core tests use throwaway kinds
   and a throwaway designation type, never an installed one, so deleting a kind's folders
   leaves the suite green, and a check in the local suite proves it.

## Where these conflict with what exists

- The chart kind and the `powered_appliance` type are named throughout core code today:
  `app/src/zbui/config.py` (`ChartPanel`, `PoweredAppliance`), `panels.py` (`Chart`, `Line`,
  `Shade`, `NUMERIC`), `device_settings.py` (`ChartRules`, `_settings`, `_designation`,
  `DESIGNATION_TYPES`, `Entry`, the switch's panel loop), `naming.py` (`name_refs`),
  `api/schemas.py` (the `Chart*`, `Designation*`, `PanelIn`, `PanelPutIn` and `PanelOut`
  models, and the chart paths in `DeviceSettingsImportOut`'s descriptions), `api/routes.py`
  (`panel_out`, `panel_chart`, `designation_out`), `cycles.py` and the running-period queries in
  `storage/repo.py`; on the web side `lib/types.ts`, `lib/panels.ts`, `lib/locationPanels.ts`,
  `lib/deviceSettings.ts`, `lib/chartPanel.ts`, `components/PanelEditor.svelte`,
  `UnplacedPanels.svelte`, `DeviceSettings.svelte`, `ChartPanel.svelte`, `routes/Device.svelte`,
  `routes/Location.svelte` (`PANELS[p.kind]`) and the panel colors in `app.css`. Decision 1
  moves all of it.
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
  tests that compare against it.
- A stored panel of a kind that is no longer installed cannot be read today: `panel_of_row`
  validates every row against `ChartPanel`, so startup would fail. This change lists it
  instead (see "A kind that is not installed").
- `DeviceSettingsSwitch.svelte` still says panels are copied "without their compare series", a
  cycles leftover; core copy cannot name a kind's settings, so it becomes generic.
- AGENTS.md says nothing outside `tests/` may import the test doubles in
  `app/tests/conftest.py`. A kind's tests now sit in the kind's folder and import them; the rule
  becomes "nothing but test code", and the image keeps every test folder out.
- [panels.md](panels.md) "Deferred" lists what a second kind needs: a discriminated union in
  the config, `panel_of` narrowing by kind, and per-kind typing of `PANELS`. This change meets
  each without a union (see "Validation"), so #18 no longer needs them.

## Problem

The chart kind and the powered-appliance type sit in the core, so a second kind (#18) would
edit a dozen core files, and removing one would too. ADR-0014's promise, that adding or
removing a kind is adding or deleting its folders, is not true yet, and nothing would show if
it stopped being true.

## Behavior

Everything a viewer, admin or operator sees stays as [chart-panel.md](chart-panel.md) and
[location-panels.md](location-panels.md) describe it, with the same routes, request and
response bodies, refusal texts, 422 `errors[].loc` paths and pages, except where this section
says otherwise. What changes: a panel or designation of a kind that is not installed (below);
`PanelOut` gains `installed`; the precedence of a 404 over a malformed `settings` on
`PUT /panels/{id}` ("Validation"); and two texts ("Pages").

### Where a kind lives

| Side | Panel kind | Designation type |
|---|---|---|
| Backend | `app/src/zbui/panels/kinds/<kind>/` | `app/src/zbui/designations/types/<type>/` |
| Web | `web/src/panels/kinds/<kind>/` | `web/src/designations/types/<type>/` |

The folder name is the kind's `kind` value (`chart`) or the type's (`powered_appliance`). A
folder holds the kind's code, its tests, and anything else only it uses. The chart's folders
hold its settings models, its route, its colors and its editor fields; the powered-appliance
type's hold its model, its editor fields, and the running periods with their queries
(`cycles.py` and the "running periods" section of `storage/repo.py`), since a designation type
answers its own periods and the chart only draws them.

The backend finds kinds with `pkgutil.iter_modules` over the `kinds` and `types` packages; the
web with `import.meta.glob('./kinds/*/index.ts', { eager: true })` and the same for types. The
set of folders found is the registry. `discover(package)` imports each folder and fails with
the folder's name if it exports no `KIND` (or `TYPE`) or one whose name differs from the
folder's. Discovery runs on first use, not when `zbui.config` is imported, so a kind may import
`zbui.config`, `zbui.registry` and the other core modules without a cycle.

### Contracts

#### Backend panel kind

`app/src/zbui/panels/kinds/<kind>/__init__.py` exports `KIND`, a `PanelKind` (defined in
`app/src/zbui/panels/kind.py`) with:

- `kind`: the discriminator value.
- `Settings`: the settings model, as the config file and the database hold it. Its name is the
  name the config's JSON Schema uses (`ChartSettings`).
- `SettingsIn` and `SettingsOut`: the API's write and read shapes of `settings`
  (`ChartSettingsIn`, `ChartSettingsOut`).
- `resolve(ctx, settings) -> view`: each entry with its device and whether it is available;
  `view.available` is the panel's availability.
- `out(ctx, view, admin) -> SettingsOut`: the read shape. It leaves out every unavailable entry
  unless `admin` is true.
- `write(ctx, settings_in, old) -> Settings`: checks a `POST` (`old` None) or `PUT` body's
  validated `settings` against the site, keeping entries equal to ones `old` holds; raises
  `ValueError` whose message starts with the path below `settings` (`lines.1.device: ...`).
  Core prefixes `settings.`, giving today's details.
- `copy(ctx, settings, at) -> Copied`: the switch's import of a config panel at path `at`
  (`panels.<id>`): the settings with references resolved to IEEE addresses, and the
  `unresolved`, `unresolved_optional` and `invalid` entries it adds, with full paths; settings
  None when the panel is not copied.
- `refs(settings) -> list[tuple[str, str]]`: `(path below settings, device reference)` pairs,
  for the rename warning (`name_refs`).
- `router`: a FastAPI `APIRouter` whose paths are relative to the panel. Core mounts it at
  `/api/v1/panels/{panel_id}` with the viewer dependency, and resolves the panel first: 404
  "panel not found" for an unknown id, a panel of another kind, or one of a kind not
  installed, before the kind's route runs. A route reads the panel and the context through
  `this_panel` and `context` from `zbui.panels.kind`.

`PanelContext`, handed to every call, holds:

- `storage`, `registry`, and `settings` (the device settings reader: `of(dev)`, `hidden(dev)`);
- `visible(dev)`: in the device list and not hidden;
- `label(dev)`: the device's label, as `device_label` answers it today;
- `designation(dev)`: the device's designation when its type is installed, else None, and
  `designation_type(d)`: that designation's `DesignationType`;
- `stale(dev)`: the device's stale-after, else the site default, else 7 days (`STATE_WINDOW`,
  which moves to core `zbui.designations.kind`);
- `now()`: the current time, from `zbui.panels.kind.utcnow`, which tests patch where they
  patch `zbui.api.routes.utcnow` today.

A kind imports from core only `zbui.panels.kind`, `zbui.designations.kind`, `zbui.api.deps`
(new: `svc`, `principal`, `require`, `Viewer`, `Admin` and `query_window` move there from
`api/routes.py`), `zbui.api.problems` (`ApiError`), `zbui.api.schemas` (`PointOut`,
`IntervalOut`, shared with the device page's series), `zbui.config` (`_Strict` and the text
validators), `zbui.text`, `zbui.registry` (`Device`, and `check_property` and `NUMERIC`, which
move there), `zbui.storage.repo` (`utcnow`, `Storage`) and `zbui.storage.tables` (`readings`).
Constants a kind's tests patch, such as `CHART_RAW_LIMIT`, live in the kind's module.

#### Backend designation type

`app/src/zbui/designations/types/<type>/__init__.py` exports `TYPE`, a `DesignationType`
(`app/src/zbui/designations/kind.py`) with:

- `kind`; `Model` (config, database and API read shape; every type has `kind` and `name`);
  `ModelIn` (the API write shape).
- `check(dev, model_in) -> Model`: checks a `PATCH` body's validated `designation` against the
  device; raises `ValueError` with the field path (`designation.property: ...`).
- `check_config(dev, model) -> list[str]`: the switch's refusals for a config designation,
  paths below `designation`.
- `periods(ctx, dev, model, start, end) -> list[(start, end, ongoing)]`: running periods in the
  window, as chart-panel.md "Running periods" defines them, with `ctx.stale(dev)` and
  `ctx.now()`.

A designation's `name` and `periods` are all a panel kind may use of it.

#### Web panel kind

`web/src/panels/kinds/<kind>/index.ts` default-exports a `PanelKind` (`web/src/panels/kind.ts`):

- `kind` and `label` (the editor's kind option, `Chart`).
- `Full`: the component a location draws, props `{ panel: ShownPanel; hours: number }`.
- `Fields`: the editor's kind-specific fields, props `{ working: <bindable>; adding: boolean }`;
  core renders title, location, kind, save and the error banner around it.
- `empty()`: working settings for a new panel; `edit(settings)`: working settings from a
  panel's `settings`; `write(working)`: the request body's `settings`. Core builds a move's
  `PUT` body as `write(edit(settings))`.
- Its styles, in a CSS file the folder's `index.ts` imports, with light and dark values (the
  chart's `--chart-1` to `--chart-8`, `--chart-shade-*` and `--chart-bar-*`).

Core types are kind-agnostic: `Panel` has `kind: string` and `settings: unknown`, and a kind
narrows `settings` to its own type inside its folder. That replaces panels.md's per-kind
typing of `PANELS`.

#### Web designation type

`web/src/designations/types/<type>/index.ts` default-exports a `DesignationType`
(`web/src/designations/kind.ts`): `kind`; `label` (`Powered appliance`, the kind option);
`term` (`Appliance`, the device page's row heading); `Fields` (props
`{ device; working: <bindable> }`); `empty(device)`; `edit(designation)`; `write(working)`;
and `describe(device, designation, tempUnit)`, the row's text. Core keeps an edit in progress
across device-list reloads, as `DeviceSettings.svelte` does today, by deriving the working
value from the stored designation's JSON text and handing it to `edit`.

### Validation

Core request and config models hold `kind` as a string and `settings` (or a designation) as
plain data, and validate them against the installed kind after the common fields:

- An unknown `kind` answers 422 at `['body', 'kind']`, as today's literal check does, with
  "Input should be one of the installed kinds: 'chart'" (or "no panel kind is installed").
- `settings` is validated with the kind's `SettingsIn`, and its errors are answered at
  `['body', 'settings', ...]`, the same paths as today. A designation's errors are answered at
  `['body', 'designation', ...]`.
- `PUT /panels/{id}` checks, in order: the body's common fields (422), the panel exists (404),
  its kind is installed (409 "panel kind `<kind>` is not installed"), then `settings` (422).
  Today a malformed `settings` answers 422 before a 404; that is the one precedence change.
- In the config file, the same applies at `panels.<n>.settings` and
  `devices.<key>.designation`.

`SiteConfig` keeps its class and its imports; the kinds it accepts come from discovery, or from
the `kinds` and `types` that `create_app` and `load_site_config` are given, so a test passes
its own. `create_app` mounts each kind's router on the app it builds. With no kind installed,
every module imports and every route answers; any panel entry is refused.

`config/zbui.schema.json` and `docs/api/openapi.json` still describe each installed kind's
settings: core injects a `oneOf` over the kinds' models, keyed by `kind`, into the generated
schemas. `PanelOut.kind` becomes a string, `PanelOut.settings` is one of the kinds'
`SettingsOut` or null, and `PanelOut` gains `installed`. `DeviceSettingsImportOut`'s
descriptions stop naming chart paths.

### A kind that is not installed

- **A stored panel of a kind not installed** (database mode) is kept as stored, settings
  untouched, and listed: `GET /panels` answers it with `installed: false`, `available: false`
  and `settings: null`, to admins as well. Its location shows "This panel's kind, `<kind>`, is
  not installed." An admin can remove it and reorder it, and it counts toward its location's 20
  panels and keeps its location from being deleted, as any panel does. `PUT` answers 409, and
  its kind's route 404. Every installed panel answers `installed: true`.
- **A stored designation of a type not installed** is kept as stored and answered as
  `designation: null`; a chart shading that device lists it unavailable. A `PATCH` that sets or
  removes the designation replaces it; one that changes only `hidden` or `stale_after` keeps
  it.
- **A config panel or designation of a kind not installed** fails config validation at startup,
  as an unknown kind does today.

### Pages

- The editor offers the installed kinds, the first by default; with none installed, it hides
  "Add panel" and says "No panel kind is installed." A panel of a kind not installed shows with
  Remove and reorder only, in the editor and in Settings' unplaced panels (no Edit, no Move).
- The editor's "(no line available)" becomes "(unavailable)", and the switch's "These panels are
  copied without their compare series, because its device is unknown or hidden:" becomes
  "These panels are copied without these entries, because their device is unknown or hidden:".
- "None of this panel's devices are available." stays core: every kind reads devices.

### Tests and checks

- Each kind's and type's backend tests sit in a `tests/` package inside its folder
  (`__init__.py`, `conftest.py`, `test_*.py`); web tests sit beside the code (`*.test.ts`).
  `app/pyproject.toml` adds `src/zbui/panels/kinds` and `src/zbui/designations/types` to
  `testpaths`, sets `pythonpath = ["."]`, and gives `src/zbui/**/tests/**` the same ruff
  ignores as `tests/**`; mypy checks them with the rest of `src`. A kind's `conftest.py` imports
  the fixtures and helpers it needs from `tests.conftest`.
- `.dockerignore` keeps `app/src/zbui/**/tests` out of the app image's build context.
- The storage legs in `.github/local-suite` run the two kind directories as well as the listed
  core files, so a kind's storage tests run on PostgreSQL and TimescaleDB with no file named.
- Core tests use `probe` and `probe_other`, throwaway panel kinds, and `probe_type`, a throwaway
  designation type, under `app/tests/kinds/`, and fixtures of their own in the web core tests.
  `test_migration_0007_keeps_settings_and_drops_the_other_kind` moves to
  `app/tests/test_migrations.py`, which names historical kinds as the migrations do.
- `.github/kind-removal` copies the tracked tree to a temporary directory, hard-links
  `web/node_modules` into it, deletes every panel kind and designation type folder on both
  sides, and runs the app's pytest with `PYTHONPATH` set to the copy's `app/src` (refusing to
  run if `zbui` imports from anywhere else), vitest, `svelte-check` and the web build. It leaves
  out the tests that compare against files naming installed kinds:
  `test_example_config_is_valid`, the `test_setup.py` tests that copy the example config,
  `test_openapi_in_sync` and `test_json_schema_in_sync`. A test that asserts what the example
  config holds for a kind, such as
  `test_example_config_designates_the_heater_and_charts_the_greenhouse`, moves into that kind's
  folder. `.github/local-suite` runs it.

## Scope

### In scope

Acceptance criteria. Each is a test unless it says otherwise.

1. **The move.** The chart kind's backend code and tests live in
   `app/src/zbui/panels/kinds/chart/`, and the powered-appliance type's, with `cycles.py` and
   the running-period queries, in `app/src/zbui/designations/types/powered_appliance/`; their
   web code, styles and tests in `web/src/panels/kinds/chart/` and
   `web/src/designations/types/powered_appliance/`. None of it is left in core.
2. **Behavior kept.** The PR lists every test file the move touches with its disposition
   (moved, converted to a throwaway kind, or unchanged) and the test counts before and after;
   a moved test keeps its assertions. `make e2e` passes with `tests/e2e/test_e2e.py` unchanged.
3. **Discovery.** `discover` imports a kind folder written to a temporary directory; a folder
   with no `KIND` (or `TYPE`), or a mismatched name, fails naming the folder. The web registry
   holds exactly the folders under `web/src/panels/kinds/` and `web/src/designations/types/`.
4. **A kind plugs in with no core change.** With `probe`, `probe_other` and `probe_type` given
   to `create_app`: a `probe` panel goes through `POST`, `PUT`, `GET /panels`,
   `GET /panels/{id}`, reorder, `DELETE`, its own route, the switch's import of a config
   `probe` panel, and the rename warning's paths; a `probe_other` panel's id on `probe`'s route
   answers 404 "panel not found"; a `probe_type` designation goes through `PATCH`, the device
   and settings responses, and the switch. 422 paths for a bad `kind` and a bad `settings`
   match today's.
5. **The chart and the type together.** In the chart's folder: a `probe_type` designation is
   shaded by a chart, using only its `name` and `periods`; a chart route given another kind's
   panel id answers 404.
6. **A kind that is not installed**, as specified above: listed with `installed: false` to
   viewers and admins; removable and reorderable; counted toward the location's limit and
   keeping the location; `PUT` 409; its stored settings unchanged after other panels are
   written and reordered; config validation fails for one in the file. A stored designation of
   an uninstalled type answers null, survives a `hidden` or `stale_after` `PATCH`, and is
   replaced by a `designation` `PATCH`. On the web, its location shows the "not installed" text,
   and the editor and the unplaced list offer only Remove and reorder for it.
7. **No kind installed.** With `kinds=[]` and `types=[]`, the app starts, `GET /panels`
   answers, and `POST /panels` answers 422 at `['body', 'kind']`; the editor says "No panel
   kind is installed."
8. **Both sides hold the same kinds.** A backend test compares the discovered kinds and types
   with the folder names under `web/src/panels/kinds/` and `web/src/designations/types/`.
9. **Core names no kind.** A source test (textual by nature: the property is what core files
   say) finds, in every file under `app/src/zbui`, `app/tests` and `web/src` outside the kind and
   type folders, `app/src/zbui/storage/migrations/` and `app/tests/test_migrations.py`, no
   import of a kind or type folder and no quoted literal equal to an installed kind or type
   name. It fails when either is added.
10. **Removal.** `.github/kind-removal` passes. `tests/ci` tests its mechanics against fakes: it
    deletes exactly the kind and type folders, runs the listed commands, and refuses when `zbui`
    resolves outside the copy. A core file importing from a kind folder makes it fail (shown
    once in the PR, red then green).
11. **Viewers.** Through `probe`: a viewer reads `settings: null` for an unavailable panel and
    no unavailable entry; a kind route answers 401 without an identity. Through the chart's
    folder: a viewer reads no unavailable line or shade entry (today's tests, moved).
12. **Pages.** The two text changes and the "no kind installed" editor state, as specified.
13. **Image.** The app image holds no `tests` folder under the installed `zbui` package
    (checked once against the e2e image and stated in the PR).
14. **Checks wired.** `.github/local-suite` runs `kind-removal`, and its storage legs run the
    kind and type directories. AGENTS.md's layout table, check table, storage test list and
    test-doubles rule say so.
15. **Generated files.** `docs/api/openapi.json` and `config/zbui.schema.json` are regenerated;
    the PR lists every difference from `main`, each tracing to this spec.
16. **Docs.** ADR-0014's rule records decision 3 and its Confirmation points here;
    `docs/architecture.md` describes the folders and the two registries; chart-panel.md,
    location-panels.md and panels.md point here where they say #76 moves the code or list
    what a second kind needs; CHANGELOG gains a line for the "not installed" listing.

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

- Kinds validate their own `settings` inside core models that hold plain data, rather than
  through a discriminated union: a union changes every 422 path (it adds the tag), cannot be
  built over zero kinds, and would make `zbui.config` import the kinds.
- Running periods belong to the powered-appliance type: a designation type answers its own
  periods, and the chart only draws them.
- A panel kind may read any installed designation's `name` and `periods`, never its other
  fields, so a second type works with the chart unchanged.
- A designation of an uninstalled type answers null rather than a placeholder; the device page
  then offers no Remove for it, and a `PATCH` still replaces or removes it.
- A stored panel or designation of an uninstalled kind keeps its stored data untouched, so
  reinstalling the kind brings it back as it was.
- `--chart-grid`, `--chart-line` and `--chart-band` stay core, since the device page's chart
  uses them; `lib/chart.ts` and `components/Chart.svelte` stay core for the same reason, and the
  kind imports their shared axis helpers.
- `PYTHONPATH` takes precedence over the editable install of `zbui` (a `.pth` path entry), so
  the removal check runs the copy's source; checked on this host before the spec was written.
- A kind's `tests/conftest.py` can import fixtures from `tests.conftest` with `pythonpath`
  set, whether the whole suite or only the kind directories run; checked in a scratch project.
- `import.meta.glob` with no match builds and passes `svelte-check` (checked by the spec gate).
- The spec grew after its first gate to fill what that gate found unspecified: validation, the
  contract members the chart already uses, the no-kind case, and viewer redaction.

## Threat model

Viewers are the other party: they read panels and kind routes, and must not learn what an
admin sees. What crosses: `GET /panels`, `GET /panels/{id}` and each kind's routes. What must
be refused, each a criterion (11, 4, 6):

- A viewer reading an unavailable panel's settings: core answers `settings: null`, whatever the
  kind.
- A viewer reading an unavailable entry (a hidden device's IEEE address or property): each
  kind's `out` leaves them out for non-admins, and each kind's tests show it.
- A kind route reached without an identity, or with another kind's or an uninstalled kind's
  panel id: core's viewer dependency and panel resolution refuse it before the kind's code
  runs.

Discovery reads only folders compiled into the image; nothing a user sends chooses which code
runs. The repository's local suite already runs gitleaks and `pip-audit`, and Dependabot
covers its dependencies.
