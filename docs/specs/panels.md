# Spec: panel registry, with on/off cycles as its first kind

Status: implemented (PR #15). Decision record:
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md).

Superseded in part by [location-panels.md](location-panels.md): panels now live on locations,
in a top-level `panels:` list or the `panels` table, with each kind's settings under
`settings` (including the device it reads), and their routes are `/api/v1/panels/{id}/...`.
The device page shows no panels.

Superseded in part by [chart-panel.md](chart-panel.md): the one kind is now `chart` (lines
from any devices, with designated appliances' running periods shaded), and `cycles` is removed.

## Problem

On/off cycle tracking is wired into the app as a one-off: a `cycles` block on a device override,
`DeviceOut.cycles`, routes under `/devices/{id}/cycles`, and a fixed "Cycles" section on the
device page. ADR-0014 makes cycles the first kind of panel: a configured, complete view for a
use case, chosen from a registry compiled into the app. This spec moves cycles into that shape
so the next kind follows a pattern rather than copying a special case.

What cycles calculate and show does not change; that stays in
[heater-cycles.md](heater-cycles.md). This spec covers only how a panel is configured, served
and placed on the page.

## Behavior

### Configuration

A device override gains `panels`, a list. Each entry names its `kind`; the rest of its fields
are that kind's settings.

```yaml
devices:
  greenhouse_plug:
    panels:
      - kind: cycles
        id: heater             # optional; defaults to the kind; unique within the device
        title: Heater          # optional; defaults to the kind's name ("Cycles")
        property: power        # the cycles settings, as in heater-cycles.md
        above: 50
        compare:
          device: outdoor_th
          property: temperature
```

- `kind` is required and selects the settings model. The only kind is `cycles`; any other value
  is a config error.
- `id` matches the config's usual id pattern (`^[a-z0-9][a-z0-9_-]{0,62}$`). Two panels on one
  device with the same id, explicit or defaulted, are a config error.
- `title` is 1 to 60 characters.
- Fields the kind does not define are a config error, as everywhere else in the config.
- The `cycles` key on a device override is removed. A config that still has it fails to load.

### API

`DeviceOut` loses `cycles` and gains `panels`: the device's panels in config order, an empty
list when it has none. A cycles panel is
`{kind: "cycles", id, title, property, above, compare: {device_id, property} | null}`, with `id`
and `title` already defaulted and `compare` resolved as before (null when unknown or hidden).

A panel's endpoints live under the panel, with the kind's name in the path so each kind's
responses have their own model in the OpenAPI document:

- `GET /api/v1/devices/{device_id}/panels/{panel_id}/cycles?from=&to=&intervals=`
- `GET /api/v1/devices/{device_id}/panels/{panel_id}/cycles/daily?days=`

They take the same parameters, apply the same validation and return the same fields as the two
endpoints in heater-cycles.md, plus `panel_id`. They read the settings of the named panel, so
two cycles panels on one device each answer for their own property and threshold. An unknown
or hidden device is a 404; so is a panel id the device does not have. The routes under
`/devices/{device_id}/cycles` are removed.

### Frontend

`web/src/lib/panels.ts` maps each kind to its component. The device page renders the device's
panels in order, each through the component for its kind, after the History section where the
Cycles section is today. Each panel is its own section headed by its `title`.

A panel component gets the device, its panel object and the selected range in hours, and
builds its endpoint URLs from the panel's `id`. The page renders panels in a keyed block, keyed
by device id and panel id, so moving from one device's page to another's (the page component is
reused) mounts fresh panel components rather than reusing one whose loads and live-event state
belong to the previous device.

Every element id a panel sets (its section heading, the daily table's caption) starts with
`panel-<panel id>-`, and so does the `uid` it passes to `Chart`, whose heading id is then
`chart-panel-<panel id>-...`. Two panels on one page then share no id, and no panel id can
collide with the page's own section ids (`hist`, `now`, `ev`, `info`, `ctl`).

The cycles component shows the panel's `title` as its section heading and in the overlay key
(`Shaded: <device label> on (<title>)`), so two panels on one device are told apart. Its
behavior is otherwise unchanged from heater-cycles.md.

## Scope

### In scope (acceptance criteria)

1. Config: `panels` accepts a list of cycles panels; `id` defaults to `cycles` and `title` to
   `Cycles`. A missing or unknown `kind`, an id not matching the pattern, two panels with the same
   id on one device, an empty title or one over 60 characters, a field the kind does not define,
   and a `cycles` key on a device override each fail validation.
2. `config/zbui.schema.json` is regenerated and `test_json_schema_in_sync` passes.
3. `DeviceOut.panels` lists a device's panels in config order with defaults applied, is `[]` for
   a device with none, and resolves `compare` to null for an unknown or hidden device.
   `DeviceOut` has no `cycles` field.
4. The two panel endpoints return what heater-cycles.md's acceptance criteria require of
   `/cycles` and `/cycles/daily`, plus `panel_id`. The existing tests in
   `app/tests/test_cycles.py` are ported to the `panels` config shape and the new paths; the
   test for a device without cycle tracking becomes the unknown-panel-id test in 6.
5. With two cycles panels on one device (different properties or thresholds), each endpoint
   answers with its own panel's settings and results.
6. Refusals: 401 and 403 as before; 404 for an unknown or hidden device and for an unknown panel
   id; the existing 422s; and 404 at `/api/v1/devices/{device_id}/cycles`. Every refusal in the
   threat model has a test, shown failing with its check removed.
7. The device page shows each panel as a section headed by its title, in config order, with the
   cycles views working as before. With two panels on one device, both render, each with its
   own data, and no element id is shared between them. Moving between two devices that each have
   a `cycles` panel loads each device's own data. Verified on a running stack in light and dark,
   with the simulator plug carrying two panels: `power` above 50 and `state`.
8. `docs/api/openapi.json` is regenerated and `test_openapi_in_sync` passes.
9. `config/zbui.example.yaml`, `docs/architecture.md` (its config example and its storage note)
   and heater-cycles.md show the `panels` shape and the new paths. The unreleased *Added* entry
   for cycle tracking in `CHANGELOG.md` is rewritten to the `panels` shape, with no separate
   *Changed* line, since the old shape was never released.
10. Any new test file that calls the panel endpoints joins the `storage-postgres` job's test list
   in `.github/workflows/ci.yml`.

### Out of scope

- The property layer from ADR-0014: controls for numeric, enum and composite properties.
- Any panel kind other than cycles.
- Panels on locations or on the dashboard; panels belong to a device. Superseded: a panel that
  combines data from more than one device is shown on its location
  ([ADR-0014](../adr/0014-property-layer-and-built-in-panels.md), "Where a panel is shown").
- Loading panel code from outside the app build.
- Editing panels from the UI, per-user panels, and layout beyond config order. Editing panels
  from the UI was later brought in by [device-settings.md](device-settings.md).
- Any change to what cycles calculate or display, beyond showing the panel title.

### Deferred

- The second panel kind brings: a discriminated union on `kind` in the config model; narrowing
  in the panel lookup so a kind-specific path given another kind's id is a 404, not a 500; and
  per-kind typing of the frontend registry, which as written only type-checks with one kind
  (issue #18). [kind-add-ons.md](kind-add-ons.md) meets each of these without a union, so #18
  no longer needs them.

### Assumptions

- Panels are a list with ids rather than one block per kind, so a two-channel relay (a heater
  and a fan) can carry two cycles panels. heater-cycles.md had put more than one cycle block per
  device out of scope; this spec brings it in.
- The kind's name sits in the endpoint path rather than a generic `/data`, so each kind keeps its
  own typed response model. With only one kind, a panel id always names a cycles panel; what a
  path for the wrong kind returns is settled when the second kind arrives (Deferred).
- No compatibility for the old `cycles` key or routes: nothing is deployed (owner, stated during
  the heater-cycles work).
- The panel `title` is the one display change: section heading and overlay key. The two-panel
  case needs it, and the rest of the cycles text is unchanged. The key keeps the device label
  and adds the title in parentheses, so the default title does not read as "Shaded: Cycles on".
- Each panel runs its own cycle queries, so two panels on one plug double heater-cycles.md's
  per-request scan cost, and both reload on the same live event (each throttled to once every
  30 seconds). Falsified by the two-panel device page loading noticeably slower than one panel.

## Threat model

What crosses the boundary: path and query parameters from authenticated users (viewer role and
up), now including `panel_id`. Panel settings come from the site config, which the owner
controls. No new ingest path and no write. Once device settings are managed in zbui, admins write
panel settings instead; [device-settings.md](device-settings.md)'s Threat model covers that.

What must be refused:

- Unauthenticated (401) or unlisted (403) callers, by the existing dependencies.
- An unknown or hidden device: 404.
- A panel id the device does not have: 404.
- A hidden compare device: never read; `compare` is null.
- The existing validation failures on `from`, `to`, `intervals` and `days`: 422.

CI runs secret scanning (gitleaks, in `.github/workflows/ci.yml`) but no dependency scanning,
and GitHub's Dependabot alerts are off; filed as issue #14. This change adds no dependency.
