# Spec: panel registry, with on/off cycles as its first kind

Status: spec, in review. Feature branch `feature/panels`. Decision record:
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md).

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

A panel component gets the device and its panel object, and builds its endpoint URLs from the
panel's `id`. Element ids inside a panel, and the `uid` it passes to `Chart` (which becomes the
chart's heading id), include the panel id, so two panels on one page do not share a heading id,
a table caption id or a chart id.

The cycles component's behavior is otherwise unchanged from heater-cycles.md.

## Scope

### In scope (acceptance criteria)

1. Config: `panels` accepts a list of cycles panels; `id` defaults to `cycles` and `title` to
   `Cycles`. A missing or unknown `kind`, an id not matching the pattern, two panels with the same
   id on one device, a field the kind does not define, and a `cycles` key on a device override
   each fail validation.
2. `config/zbui.schema.json` is regenerated and `test_json_schema_in_sync` passes.
3. `DeviceOut.panels` lists a device's panels in config order with defaults applied, is `[]` for
   a device with none, and resolves `compare` to null for an unknown or hidden device.
   `DeviceOut` has no `cycles` field.
4. The two panel endpoints return what heater-cycles.md's acceptance criteria require of
   `/cycles` and `/cycles/daily`, plus `panel_id`. The existing cycle tests pass against the
   new paths.
5. With two cycles panels on one device (different properties or thresholds), each endpoint
   answers with its own panel's settings and results.
6. Refusals: 401 and 403 as before; 404 for an unknown or hidden device and for an unknown panel
   id; the existing 422s; and 404 at `/api/v1/devices/{device_id}/cycles`.
7. The device page shows each panel as a section headed by its title, in config order, with the
   cycles views working as before. With two panels on one device, both render, and no element id
   is shared between them. Verified on a running stack, in light and dark.
8. `docs/api/openapi.json` is regenerated and `test_openapi_in_sync` passes.
9. `config/zbui.example.yaml`, `docs/architecture.md` and heater-cycles.md show the `panels`
   shape and the new paths; `CHANGELOG.md` has a Changed line.

### Out of scope

- The property layer from ADR-0014: controls for numeric, enum and composite properties.
- Any panel kind other than cycles.
- Panels on locations or on the dashboard; panels belong to a device.
- Loading panel code from outside the app build.
- Editing panels from the UI, per-user panels, and layout beyond config order.
- Any change to what cycles calculate or display.

### Deferred

None yet.

### Assumptions

- Panels are a list with ids rather than one block per kind, so a two-channel relay (a heater
  and a fan) can carry two cycles panels. heater-cycles.md had put more than one cycle block per
  device out of scope; this spec brings it in.
- The kind's name sits in the endpoint path rather than a generic `/data`, so each kind keeps its
  own typed response model. With only one kind, a panel id always names a cycles panel; what a
  path for the wrong kind returns is settled when the second kind arrives.
- No compatibility for the old `cycles` key or routes: nothing is deployed (owner, stated during
  the heater-cycles work).
- The panel `title` is the section heading only; the cycles summary text keeps naming the
  property it measures.

## Threat model

What crosses the boundary: path and query parameters from authenticated users (viewer role and
up), now including `panel_id`. Panel settings come from the site config, which the owner
controls. No new ingest path and no write.

What must be refused:

- Unauthenticated (401) or unlisted (403) callers, by the existing dependencies.
- An unknown or hidden device: 404.
- A panel id the device does not have: 404. A panel id is only ever looked up among the
  device's own configured panels, never used to build a query or a file path.
- A hidden compare device: never read; `compare` is null.
- The existing validation failures on `from`, `to`, `intervals` and `days`: 422.

CI runs secret scanning (gitleaks, in `.github/workflows/ci.yml`) but no dependency scanning,
and GitHub's Dependabot alerts are off; filed as issue #14. This change adds no dependency.
