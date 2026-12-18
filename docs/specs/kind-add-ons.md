# Spec: panel kinds and designation types as add-on folders

Status: implemented (PR #100). Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md) ("A kind is an add-on; panel
support is core") and moves what [chart-panel.md](chart-panel.md) built into that shape.

Amended by [kind-route-prefix.md](kind-route-prefix.md): core mounts a kind's router at
`/api/v1/panels/{panel_id}/<kind>`, so two kinds' routes never shadow each other (#105).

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
  must run on TimescaleDB too ([storage-test-reset.md](storage-test-reset.md)), without core
  naming the kind.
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
`PanelOut` gains `installed`; the unknown-kind and unknown-type 422 texts, the settings errors
of a body whose `kind` is not an installed one and the field errors of a designation whose
`kind` is not, the settings errors of a `PUT` whose common fields fail, and two orderings on
`PUT /panels/{id}` ("Validation"); and two texts ("Pages").

### Where a kind lives

| Side | Panel kind | Designation type |
|---|---|---|
| Backend | `app/src/zbui/panels/kinds/<kind>/` | `app/src/zbui/designations/types/<type>/` |
| Web | `web/src/panels/kinds/<kind>/` | `web/src/designations/types/<type>/` |

The folder name is the kind's `kind` value (`chart`) or the type's (`powered_appliance`). A
folder holds the kind's code, its tests, and anything else only it uses. The chart's folders
hold its settings models, its route, its colors and its editor fields; the powered-appliance
type's hold its model and its editor fields, and it answers its own periods, which the chart
only draws. The running rule it shares with the `running` type, with its queries
(`Storage.on_before`, `on_changes`, `first_off_from` and `last_reading`, which left
`storage/repo.py` as functions over `Storage.engine` and `readings`), lives in core's
`app/src/sensable/designations/running.py` and `queries.py`
([designation-kinds.md](designation-kinds.md)).
`rollup` and `prune`, under the same header in `repo.py`, are core and stay, and so does
`latest_values`, which nothing calls (#102).

`app/src/zbui/panels.py` becomes the package `app/src/zbui/panels/` (its code in
`panels/__init__.py`, beside `kind.py` and `kinds/`), and `app/src/zbui/designations/` is a new
package holding `kind.py` and `types/`.

The backend finds kinds with `pkgutil.iter_modules` over the `kinds` and `types` packages; the
web with `import.meta.glob('./kinds/*/index.ts', { eager: true })` and the same for types. The
set of folders found is the registry. `discover(package)` imports each folder and fails with
the folder's name if it exports no `KIND` (or `TYPE`) or one whose name differs from the
folder's. It lives in `zbui.discovery`, which imports nothing from `zbui`, and runs on first
use, not when `zbui.config` is imported, so a kind may import `zbui.config`, `zbui.registry`
and the other core modules without a cycle. On the web, a core test checks that each
registered kind's `kind` equals its folder name.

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
- `router`: a FastAPI `APIRouter` whose paths are relative to the panel's kind path. Core
  mounts it at `/api/v1/panels/{panel_id}/<kind>` with the viewer dependency, so a route at `""`
  answers at that path itself and two kinds never share one
  ([kind-route-prefix.md](kind-route-prefix.md)). Core resolves the panel first: 404
  "panel not found" for an unknown id, a panel of another kind, or one of a kind not
  installed, before the kind's route runs. A route reads the panel and the context through
  `this_panel` and `context` from `sensable.panels.kind`.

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
`api/routes.py`), `zbui.api.problems` (`ApiError`), `zbui.api.schemas` (`PointOut`, shared
with the device page's series; `IntervalOut` moves to the chart's folder, its only user),
`zbui.config` (`_Strict` and the text validators), `zbui.text`, `zbui.registry` (`Device`,
and `check_property` and `NUMERIC`, which move there), `zbui.storage.repo` (`utcnow`,
`Storage`) and `zbui.storage.tables` (`readings`).
Constants a kind's tests patch, such as `CHART_RAW_LIMIT`, live in the kind's module.

#### Backend designation type

`app/src/zbui/designations/types/<type>/__init__.py` exports `TYPE`, a `DesignationType`
(`app/src/zbui/designations/kind.py`) with:

- `kind`; `Model` (config, database and API read shape; every type has `kind` and `name`);
  `ModelIn` (the API write shape). Both declare `kind: Literal["<folder name>"]`, which
  `discover` checks, so the schemas' designation `oneOf` has exactly one match.
- `check(dev, model_in) -> Model`: checks a `PATCH` body's validated `designation` against the
  device; raises `ValueError` with the field path (`designation.property: ...`).
- `check_config(dev, model) -> list[str]`: the switch's refusals for a config designation,
  paths below `designation`.
- `periods(ctx, dev, model, start, end) -> list[(start, end, ongoing)]`: running periods in the
  window, as chart-panel.md "Running periods" defines them, with `ctx.stale(dev)` and
  `ctx.now()`.
- `kinded` (default false): offered once per device kind an admin makes; its `Model` and
  `ModelIn` then declare `device_kind`, which core checks
  ([designation-kinds.md](designation-kinds.md)).

A designation's `name` and `periods` are all a panel kind may use of it.

#### Web panel kind

`web/src/panels/kinds/<kind>/index.ts` default-exports a `PanelKind` (`web/src/panels/kind.ts`):

- `kind` and `label` (the editor's kind option, `Chart`).
- `Full`: the component a location or the home page draws, props
  `{ panel: ShownPanel; hours: number; level?: 2 | 3 }`, where `level` is its title's heading
  level, 2 when not given ([home-panels.md](home-panels.md)).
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
`term` (`Appliance`, the device page's row heading); `hint` (the line under the editor's
heading); `applies(device)`, whether the type can be set on the device, which must agree with
the server type's `check` ([designation-applies.md](designation-applies.md)); `Fields` (props
`{ device; working: <bindable> }`); `empty(device)`;
`edit(designation)`; `write(working)`; `describe(device, designation, tempUnit)`, the row's
text; and `kinded` (optional), which must agree with the server type's, for a type offered once
per device kind, core adding `device_kind` to what `write` returns
([designation-kinds.md](designation-kinds.md)). Core keeps an edit in progress
across device-list reloads, as `DeviceSettings.svelte` does today, by deriving the working
value from the stored designation's JSON text and handing it to `edit`.

### Validation

Core request, response and config models hold a panel's `kind` as a string and its `settings`,
and a designation, as plain data (`Any`); the kind's own models validate them. Request bodies
are validated before the route handler runs, as FastAPI's own validation is today, by a core
dependency that takes the body as `Any` through `Body()`, so FastAPI still answers invalid JSON
(`json_invalid` at `['body', <position>]`) and a missing body (`missing` at `['body']`) itself,
then validates the parsed value by hand and raises `RequestValidationError`. Every model, core
and kind, is validated with `from_attributes=True`, as FastAPI validates a body field today, so
a body that is not a JSON object (JSON `null`, `text/plain`, a list, a string, no content type)
answers today's `model_attributes_type` at `['body']`, and so does a `settings` or a non-null
`designation` that is not an object, at its own path. The dependency takes `Admin` as a
sub-dependency, so 401 and 403 answer before any 422 the dependency raises, as today, and a
caller who may not write learns nothing about the installed kinds. Invalid JSON still answers
422 before them, since FastAPI parses the body before it resolves dependencies, as today; that
error names no kind.

- **`POST /panels`.** The body is validated with the core model; when its `kind` is an
  installed one and `settings` is present, `settings` is also validated with the kind's
  `SettingsIn`, whether or not the core fields passed, and the errors of both are answered
  together, settings errors with today's `loc`, `type` and `msg`
  (`['body', 'settings', 'lines', 0, ...]`). A missing `settings` answers only "Field
  required".
- **A designation in `PATCH /devices/{id}/settings`.** The body is validated with the core
  model; when `designation` is an object whose `kind` is an installed type, the whole
  designation is also validated with the type's `ModelIn`, whether or not the other fields
  passed, and the errors are answered together at `['body', 'designation', ...]` with today's
  `loc`, `type` and `msg`.
- **A `kind` that is missing, not a string, or not installed** answers 422 at `['body', 'kind']`
  ("Field required", the string error, or `literal_error` raised as a `PydanticCustomError` with
  "Input should be one of the installed panel kinds: 'chart'", or "No panel kind is installed"),
  and `settings` is not validated, so its errors are not listed. Today the text is "Input should
  be 'chart'" and settings errors are listed beside it.
- **A designation `kind`** that is missing, not a string or not installed is answered the
  same way at `['body', 'designation', 'kind']`, and the designation's other fields are not
  validated, so their errors are not listed (today they are), with "Input should be one of
  the installed designation types: 'powered_appliance'" (or "No designation type is
  installed"), where today it answers "Input should be 'powered_appliance'".
- **`POST /panels`** keeps today's order: 422, then 409 "switch first" in config mode, then the
  handler's checks.
- **`PUT /panels/{id}`** has no `kind`, so its `settings` are validated with the stored panel's
  kind, and the dependency checks, in order: the body's common fields (422, listing only those
  errors when there are any), then 409 "switch first" in config mode, then the panel exists
  (404), then its kind is installed (409 "This panel's kind, `<kind>`, is not installed."), then
  `settings` (422). Today a malformed `settings` answers 422 before the 409 "switch first" and
  before a 404, and is listed beside common-field errors; those are the changes on `PUT`.
- **In the config file**, the same applies at `panels.<n>.kind`, `panels.<n>.settings` and
  `devices.<key>.designation`, with the same texts, each raised as a `PydanticCustomError`.

`SiteConfig` and the config-reading code take the installed kinds from a pydantic validation
context: `SiteConfig.model_validate(data, context={"kinds": ..., "types": ...})`, discovery's
when the context is absent. `load_site_config(path, kinds=None, types=None)` passes them on;
the tests' `site_config(...)` helper takes `kinds` and `types` and passes them the same way.
`create_app(settings, cfg, kinds=None, types=None)` takes the same lists, discovery's when
None; it refuses a `cfg` holding a panel or designation of a kind not in them, and mounts each
kind's router on the app it builds. With no kind installed, every module imports, every route
answers, and any panel or designation entry is refused.

Stored rows keep their settings and designations as raw JSON: `panel_rows`, `panel_of_row`
and `Entry` hold the raw value and the kind name, and validate with the kind's model only when
the kind is installed, so a row of an uninstalled kind is read, listed and written back
unchanged.

`config/zbui.schema.json` (`zbui.config.site_config_schema(kinds, types)`, which
`python -m zbui schema` calls with discovery's kinds) and `docs/api/openapi.json` (core's
`app.openapi`, post-processing FastAPI's) still describe each installed kind's settings. The
routes that validate by hand declare their request body through `openapi_extra`, as a `$ref`
to the core model's schema, and core adds those models (`PanelIn`, `PanelPutIn`,
`DeviceSettingsIn`) and their nested definitions to `components/schemas`, since FastAPI adds
only models a route declares, and drops the `"title": "Body"` FastAPI merges beside the `$ref`,
so each request body is a bare `$ref` as today. Core adds each kind's and type's models under
their own names to `$defs` (`components/schemas` in OpenAPI), and:

- gives each panel object with a `kind` (the config's panel and `PanelIn`) a `oneOf` with one
  variant per installed kind:
  `{"properties": {"kind": {"const": "<kind>"}, "settings": {"$ref": ".../<Name>"}}}`, so the
  variant is chosen by the sibling `kind`;
- gives `PanelPutIn.settings` an `anyOf` of the installed kinds' `SettingsIn` models;
- gives `PanelOut` a `oneOf` of one variant per installed kind,
  `{"properties": {"kind": {"const": "<kind>"}, "installed": {"const": true}, "settings":
  <that kind's SettingsOut, or null>}}`, plus one variant with `installed: {"const": false}`
  and `settings: null`, so a listed, an unavailable and an uninstalled panel each match exactly
  one variant;
- describes a designation, whose type's model is the whole object and holds its own `kind`
  const, as a `oneOf` of `$ref`s to the installed types' models (`ModelIn` in
  `DeviceSettingsIn`; `Model` in the config's device entry, `DeviceOut` and
  `DeviceSettingsOut`), inside an `anyOf` with null in every place, since each accepts or
  answers `designation: null`.

With none installed, each panel `kind` property and `PanelPutIn.settings` is `{"not": {}}` (no
value matches), every designation place is null only, `PanelOut` keeps only its
`installed: false` variant, and no empty `oneOf` or `anyOf` is written, since that is not valid
JSON Schema. `PanelOut.kind` becomes a string and `PanelOut` gains `installed`, and the web
types are `kind: string` with `unknown` data.
`DeviceSettingsImportOut`'s descriptions stop naming chart paths.

### A kind that is not installed

- **A stored panel of a kind not installed** (database mode) is kept as stored, settings
  untouched, and listed: `GET /panels` answers it with `installed: false`, `available: false`
  and `settings: null`, to admins as well. Its location shows "This panel's kind, `<kind>`, is
  not installed." An admin can remove it and reorder it, and it counts toward its location's 20
  panels and keeps its location from being deleted, as any panel does. `PUT` answers 409, and
  its kind's route 404. Every installed panel answers `installed: true`. Reinstalling the kind
  brings the panel back as it was stored.
- **A stored designation of a type not installed** is kept as stored and answered as
  `designation: null`; a chart shading that device lists it unavailable. A `PATCH` that sets
  the designation replaces it, one that sets `designation: null` removes it, and one that
  changes only `hidden` or `stale_after` keeps it.
- **A config panel or designation of a kind not installed** fails config validation at startup,
  as an unknown kind does today.

### Pages

- The editor offers the installed kinds, the first by default; with none installed, it hides
  "Add panel" and says "No panel kind is installed." A panel of a kind not installed offers
  only Remove and reorder in the editor, and only Remove in Settings' unplaced panels (no Edit,
  no Move; an unplaced panel has no location to be ordered in).
- The editor's "(no line available)" becomes "(unavailable)", and the switch's "These panels are
  copied without their compare series, because its device is unknown or hidden:" becomes
  "These panels are copied without these entries, because their device is unknown or hidden:".
- "None of this panel's devices are available." stays core: every kind reads devices.

### Tests and checks

- Each kind's and type's backend tests sit in a `tests/` package inside its folder
  (`__init__.py`, `conftest.py`, `test_*.py`); web tests sit beside the code (`*.test.ts`).
  `app/pyproject.toml` adds `src/zbui/panels/kinds` and `src/zbui/designations/types` to
  `testpaths`, sets `pythonpath = ["."]`, and gives `src/zbui/**/tests/**` the same ruff
  ignores as `tests/**`. mypy leaves them out (`[tool.mypy] exclude`), as `make lint`'s
  `mypy src` leaves out `app/tests` today, since a kind's tests import `tests.conftest`, which is
  not type-clean. A kind's `conftest.py` imports the fixtures and helpers it needs from
  `tests.conftest`.
- The wheel leaves them out: `[tool.hatch.build.targets.wheel]` gains
  `exclude = ["src/zbui/**/tests"]`, which holds for the image's `pip wheel .` and any other
  build.
- The storage run in `.github/local-suite` runs the two kind directories as well as the listed
  core files, so a kind's storage tests run on TimescaleDB with no file named.
  `app/tests/test_migrations.py` joins the listed files, in `local-suite` and AGENTS.md, so
  migration 0007's test keeps running there, marked `empty_schema` as it migrates for itself.
- Core tests use `probe` and `probe_other`, throwaway panel kinds, and `probe_type`, a throwaway
  designation type, under `app/tests/kinds/`, and fixtures of their own in the web core tests;
  `probe_kinded`, a throwaway kinded type, joined them with
  [designation-kinds.md](designation-kinds.md).
  `test_migration_0007_keeps_settings_and_drops_the_other_kind` moves to
  `app/tests/test_migrations.py`, which names historical kinds as the migrations do.
- `.github/kind-removal` copies the tracked tree to a temporary directory, hard-links
  `web/node_modules` into it, deletes every panel kind and designation type folder on both
  sides, and runs the app's pytest with `PYTHONPATH` set to the copy's `app/src` (refusing to
  run if `zbui` imports from anywhere else), vitest, `svelte-check` and the web build. It leaves
  out the tests that compare against files naming installed kinds:
  `test_example_config_is_valid`, the `test_setup.py` tests that copy the example config,
  `test_openapi_in_sync` and `test_json_schema_in_sync`. A test that asserts what the example
  config holds for a kind moves into that kind's folder:
  `test_example_config_designates_the_heater_and_charts_the_greenhouse` splits into a
  designation half in the type's folder and a chart half in the chart's, each finding the
  example config from the repository root. `.github/local-suite` runs `kind-removal`.

## Scope

### In scope

Acceptance criteria. Each is a test unless it says otherwise.

1. **The move.** The chart kind's backend code and tests live in
   `app/src/zbui/panels/kinds/chart/`, and the powered-appliance type's, with `cycles.py` and
   the running-period queries, in `app/src/zbui/designations/types/powered_appliance/`; their
   web code, styles and tests in `web/src/panels/kinds/chart/` and
   `web/src/designations/types/powered_appliance/`. None of it is left in core. (The running
   rule and its queries later moved to core's `app/src/sensable/designations/running.py` and
   `queries.py`, shared with the `running` type: [designation-kinds.md](designation-kinds.md).)
2. **Behavior kept.** The PR lists every test file the move touches with its disposition
   (moved, converted to a throwaway kind, or unchanged) and the test counts before and after;
   a moved test keeps its assertions. `make e2e` passes with `tests/e2e/test_e2e.py` unchanged.
3. **Discovery.** `discover` imports a kind folder written to a temporary directory; a folder
   with no `KIND` (or `TYPE`), a mismatched name, or a type whose `Model` or `ModelIn` does
   not declare `kind` as the folder's literal, fails naming the folder. The web registry
   holds exactly the folders under `web/src/panels/kinds/` and `web/src/designations/types/`,
   and each registered kind's and type's `kind` equals its folder name.
4. **A kind plugs in with no core change.** With `probe`, `probe_other` and `probe_type` given
   to `create_app`: a `probe` panel goes through `POST`, `PUT`, `GET /panels`,
   `GET /panels/{id}`, reorder, `DELETE`, its own route, the switch's import of a config
   `probe` panel, and the rename warning's paths; a `probe_other` panel's id on `probe`'s route
   answers 404 "panel not found"; a `probe_type` designation goes through `PATCH`, the device
   and settings responses, and the switch. The tests' `site_config(kinds=..., types=...)`
   builds the config these run on, and `create_app` refuses a config holding a kind it was not
   given.
5. **Validation**, as "Validation" specifies, through `probe` and `probe_type`: a missing,
   non-string or unknown panel or designation `kind` answers 422 at its path, the unknown one
   with the new text and `literal_error`, and none lists settings or designation field errors; a
   non-admin with a malformed body that is valid JSON answers 403, and no identity 401; a `POST`
   body with a bad common field and bad `settings` answers both errors, with today's `loc`,
   `type` and `msg` for the settings ones, including a `settings` and a body that are not
   objects; a `PATCH` with a bad `hidden` and a bad designation field answers both, and a
   `designation` of `"x"` answers `model_attributes_type` at `['body', 'designation']`; invalid
   JSON (`json_invalid` at `['body', <position>]`), an empty body (`missing` at `['body']`), and
   a JSON `null` and a `text/plain` body (`model_attributes_type` at `['body']`) answer as
   today; a missing `settings` answers only "Field required"; `POST` answers 422 before the
   config-mode 409; `PUT` answers, in order, the common-field 422 (alone), the config-mode 409,
   the 404, the not-installed 409 and the settings 422. The same texts hold in the config file
   at `panels.<n>.kind`, `panels.<n>.settings` and `devices.<key>.designation`.
6. **The chart and the type together.** In the chart's folder: a `probe_type` designation is
   shaded by a chart, using only its `name` and `periods`; a chart route given another kind's
   panel id answers 404; a shade entry whose device holds a designation of an uninstalled type
   is listed unavailable.
7. **A kind that is not installed**, as specified above: listed with `installed: false` to
   viewers and admins; removable and reorderable; counted toward the location's limit and
   keeping the location; `PUT` 409; its stored settings unchanged after other panels are
   written and reordered, and the panel listed as stored once its kind is given again; config
   validation fails for a panel, and for a designation, of a kind not given. A stored
   designation of an uninstalled type answers null, survives a `hidden` or `stale_after`
   `PATCH`, is replaced by a `designation` `PATCH` and removed by a `designation: null` one. On
   the web, its location shows the "not installed" text, the editor offers only Remove and
   reorder for it, and the unplaced list only Remove.
8. **No kind installed.** With `kinds=[]` and `types=[]`, the app starts, `GET /panels`
   answers, `POST /panels` answers 422 at `['body', 'kind']`, and the generated OpenAPI and
   config schema hold no empty `oneOf` or `anyOf`, and the config schema and each OpenAPI
   component schema pass `jsonschema`'s `Draft202012Validator.check_schema`
   (`jsonschema>=4.18` joins `app`'s `dev` extras); the editor hides "Add panel" and says "No
   panel kind is installed."
9. **Both sides hold the same kinds.** A backend test compares the discovered kinds and types
   with the folder names under `web/src/panels/kinds/` and `web/src/designations/types/`.
10. **Core names no kind.** A source test (textual by nature: the property is what core files
    say) finds, in every file under `app/src/zbui`, `app/tests` and `web/src` outside the kind
    and type folders, `app/src/zbui/storage/migrations/` and `app/tests/test_migrations.py`, no
    import of a kind or type folder and no quoted literal equal to an installed kind or type
    name. It fails when either is added.
11. **Removal.** `.github/kind-removal` passes. `tests/ci` tests its mechanics against fakes: it
    deletes exactly the kind and type folders, runs the listed commands, and refuses when `zbui`
    resolves outside the copy. A core file importing from a kind folder makes it fail (shown
    once in the PR, red then green).
12. **Viewers.** Through `probe`: a viewer reads `settings: null` for an unavailable panel and
    no unavailable entry; a kind route answers 401 without an identity, and 404 for a
    `probe_other` or uninstalled panel's id. Through the chart's folder: a viewer reads no
    unavailable line or shade entry (today's tests, moved).
13. **Pages.** The two text changes and the "no kind installed" editor state, as specified;
    an edit in progress on a `probe_type` designation survives a device-list reload.
14. **Image.** Checked once and stated in the PR, not a test: a wheel built from `app/` with
    `pip wheel` (build isolation fetches `hatchling`, as the Dockerfile's build does) holds no
    `tests` folder under `zbui`, and neither does the e2e image's installed package.
15. **Checks wired.** `.github/local-suite` runs `kind-removal`, and its storage run runs the
    kind and type directories and `test_migrations.py`. AGENTS.md's layout table, check table,
    storage test list and test-doubles rule say so.
16. **Generated files.** `docs/api/openapi.json` and `config/zbui.schema.json` are regenerated; a
    test in the chart's folder, using `jsonschema`, validates a chart panel and a `probe` panel
    against a config schema generated with both kinds and refuses a `probe` panel carrying settings
    only the chart accepts (a line `label`), and validates a listed chart panel, an unavailable one
    and an uninstalled one against the OpenAPI `PanelOut` schema (resolving `$ref`s against the
    document's `components`) generated with both kinds; each schema generated with no kind, one and
    two passes `check_schema`; every `$ref` in both generated documents resolves; a `probe` panel
    validates against the `PanelIn` and `PanelPutIn` request schemas, and a `probe_type` designation
    and null against the `designation` property of `DeviceSettingsIn`, `DeviceOut` and the config
    schema's device entry; the PR lists every difference from `main`, each tracing to this spec.
17. **Docs.** ADR-0014's rule records decision 3 and its Confirmation points here (done in
    the spec commits); `docs/architecture.md` describes the folders and the two registries;
    chart-panel.md, location-panels.md and panels.md point here where they say #76 moves the
    code or list what a second kind needs; CHANGELOG gains a line for the "not installed"
    listing.

### Out of scope

- A second panel kind or designation type (#18).
- Kinds loaded at runtime, installed separately, or kept outside the repository (ADR-0014).
- Mapping a 422 to the field it names in the editor.
- More than one designation per device.
- Removing `Storage.latest_values`, which nothing calls (#102).
- #97 (chart colors on a scheme change) and #98 (editor card spacing): behavior fixes, kept
  out of a move whose evidence is unchanged behavior.

### Deferred

None. Two kinds' routes shadowing each other (#105) is settled by
[kind-route-prefix.md](kind-route-prefix.md).

### Assumptions

- Kinds validate their own `settings` inside core models that hold plain data, rather than
  through a discriminated union: a union changes every 422 path (it adds the tag), cannot be
  built over zero kinds, and would make `zbui.config` import the kinds.
- Running periods belong to the powered-appliance type: a designation type answers its own
  periods, and the chart only draws them.
- A panel kind may read any installed designation's `name` and `periods`, never its other
  fields, so a second type works with the chart unchanged. This is a convention a kind's review
  holds it to, not something core enforces.
- Validation runs before the handler and reports core and settings errors together, rather
  than in two stages after the handler starts: that keeps today's 422 bodies and today's
  422-before-409 order everywhere a body names its `kind`, leaving only the changes listed in
  "Validation".
- On `PUT`, common-field errors answer alone rather than beside settings errors: listing both
  would need the stored panel's kind before the 422, moving the 404 and the config-mode 409
  ahead of every malformed body.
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
  set, whether the whole suite or only the kind directories run; checked in a scratch project
  (`pytest`, `pytest <kind dir>`, and a kind file with a core file).
- `import.meta.glob` with no match builds and passes `svelte-check` (checked by the spec gate).
- `periods` is a coroutine, since it reads storage; the chart's route awaits it.
- A test in one folder that needs a kind or type from another skips when that one is not
  installed (`needs_appliance` in the chart's tests, `needs_chart` in the type's), so either
  folder can be deleted alone. With both installed, nothing skips.
- `.github/kind-removal` leaves out the `test_setup.py` tests that copy the example config by a
  marker, `example_config`, rather than by name, so a new such test is one decorator rather than
  an edit to the script. It copies the working tree's tracked files rather than `HEAD`, so a
  local run checks uncommitted edits; in `merge-queue`'s clone the two are the same.
- A kind's `copy` copies no settings for a panel with any invalid entry, as the switch did
  before; only the paths are listed.
- The OpenAPI models `kind_schemas` adds carry no `default: null`, as FastAPI's own carry none
  (it encodes its document with `exclude_none`), so `DeviceSettingsIn` reads as it did.
- The switch's refusals for a property the device does not report say `property:` twice, as
  they did before the move; #104 fixes it.
- Frontend details the spec left open, decided in the web half: a kind's settings editor takes
  a `busy` prop, and a type's fields a `describedby` id, from the core; a type's `write` returns
  the whole designation; the designation section is hidden while no type is installed, and
  picking a type resets its fields; the not-installed text sets the kind in `<code>`; registry
  lookups of a kind the core has already checked use `!`; the registry tests list the folders
  with a lazy glob, and component tests that draw a chart stub uPlot; `chart.css` gives its dark
  values through `prefers-color-scheme`.
- A designation type gives the line under the editor's heading (`hint`), so the core copy names
  no type; the powered appliance's is today's text.
- The spec grew after each of its five gates to fill what the gate found unspecified:
  validation and its ordering, how tests pass their own kinds, the generated schemas, stored
  rows of an uninstalled kind, the contract members the chart already uses, the no-kind case,
  and viewer redaction. The rounds found 19, 17, 10, 7 and 8; the fifth's fixes were checked
  by a narrow independent pass rather than a sixth gate, and the code gate reads the whole spec
  again.

## Threat model

Viewers are the other party: they read panels and kind routes, and must not learn what an
admin sees. What crosses: `GET /panels`, `GET /panels/{id}` and each kind's routes. What must
be refused, each a criterion (12, 4, 7, 5):

- A viewer reading an unavailable panel's settings: core answers `settings: null`, whatever the
  kind.
- A viewer reading an unavailable entry (a hidden device's IEEE address or property): each
  kind's `out` leaves them out for non-admins, and each kind's tests show it. Core cannot
  check what a kind's `out` returns, so this holds by review: each kind's spec carries a
  viewer criterion, as chart-panel.md does and criterion 12 keeps.
- A kind route reached without an identity, or with another kind's or an uninstalled kind's
  panel id: core's viewer dependency and panel resolution refuse it before the kind's code
  runs.
- A caller who may not write, sending a malformed body: the admin check answers 401 or 403
  before validation, so no 422 names the installed kinds (criterion 5). Invalid JSON answers
  its parse error first, as today, and that names no kind.

Discovery reads only folders compiled into the image; nothing a user sends chooses which code
runs. The repository's local suite already runs gitleaks and `pip-audit`, and Dependabot
covers its dependencies.
