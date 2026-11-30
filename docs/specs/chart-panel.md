# Spec: a chart panel that compares devices, and designations on devices

Status: spec, in review. Feature branch `feature/chart-panel`. Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md) and builds on
[location-panels.md](location-panels.md), whose core (placement, order, the editor shell, the
switch, panel-addressed routes) this keeps.

## Audience

The owner, who settles the decisions below, and whoever builds the change, who takes the
behavior and the acceptance criteria from here. Operators land here to learn what replaces the
cycles panel and what to change in `config/zbui.yaml`.

## Decisions so far

The owner, 2026-11-29:

1. **The panel the owner wanted from the start compares devices on one chart.** For example,
   several thermometers' temperatures overlaid on one time axis, together with what a smart
   plug says about the heater it supplies. The cycles kind built so far is not that panel.
2. **Lines for each thermometer, and shaded regions for the times the heater is on.** Nothing
   else is calculated on the chart.
3. **The plug and what is plugged into it are different things.** A plug that supplies a heater
   is a designation the owner makes about the setup: the shading means the heater is running,
   not that the plug's relay is on, and the chart names the heater, not the plug.
4. **The designation is made on the plug, once.** Every panel that shows the heater reads that
   one designation rather than repeating the threshold and the name.
5. **Designations are modular.** Other devices will need other designations that specify other
   metrics; no use case for one yet. Adding or removing a designation type must be as trivial
   as adding or removing a panel kind.
6. **The cycles kind is removed, and so is the summary.** No "times today" counts and no
   dashboard summary line for a panel.
7. **The first designation type is "powered appliance".** The owner names it ("Heater"), and
   it reads one plug property against a threshold ("running above 50 W"), giving one metric:
   running or not. A fan or pump on a plug uses the same type. Each designation type is an
   add-on, found like a panel kind, with plain-data settings (ADR-0014).
8. **A line is any numeric property of any visible device, and a panel holds any number of
   lines.** Which property depends on what is being compared: temperature for thermometers,
   moisture for soil sensors, and so on.
9. **Two PRs.** This one ships the behavior, with the chart kind and the powered-appliance type
   in the core, and removes the cycles kind and the summary. Issue #76 then moves both into
   add-on folders found by discovery.

## Where these conflict with what exists

- [heater-cycles.md](heater-cycles.md), [panels.md](panels.md) and ADR-0014 make cycles the
  first panel kind; decision 6 removes it. Each gets a note that this spec supersedes it.
- [location-panels.md](location-panels.md) criterion 16 puts a summary line for each panel on
  the dashboard; decision 6 removes it.
- The cycles view's text names the plug ("On means Greenhouse outlet power above 50 W."), which
  decision 3 says is the wrong subject.
- Issue #76 moves the cycles kind into its own folders; with cycles removed, the chart kind and
  the powered-appliance type are what it moves. Issue #78 concerns the cycles kind's compare
  setting and closes with it. Issue #18 asks what a second panel kind needs; the chart kind
  replaces the first rather than joining it, so #18 stays open for the next one.
- A database switched under phase 1 can already hold cycles panels. They cannot become chart
  panels without a designation nobody made, so the migration removes them (see "Storage").

## Problem

The cycles kind tracks one device against a threshold and draws one comparison series behind
it. The owner wants any number of series from any devices on one chart, with an appliance's
running periods shaded, and the appliance named as a fact about the plug rather than a setting
of each panel. What changes:

- **Backend:** `app/src/zbui/config.py` (`CyclesSettings`, `CyclesPanel`, `Panel`,
  `DeviceOverride`), `app/src/zbui/cycles.py`, `app/src/zbui/panels.py`,
  `app/src/zbui/device_settings.py` (`Entry`, `holds_setting`, `plan_import`,
  `update_settings`, the panel writes), `app/src/zbui/naming.py` (`name_refs`),
  `app/src/zbui/storage/tables.py` and `repo.py`, `app/src/zbui/api/routes.py` and
  `schemas.py`, and a new migration `0007_designations.py`.
- **Web:** `web/src/components/Cycles.svelte`, `DailyChart.svelte` and `PanelSummary.svelte`
  go; `Chart.svelte`'s single-series chart stays for the device page; a new
  `ChartPanel.svelte` draws a chart panel; `PanelEditor.svelte`, `DeviceSettings.svelte`,
  `UnplacedPanels.svelte`, `web/src/lib/panels.ts`, `locationPanels.ts`, `deviceSettings.ts`,
  `types.ts`, `web/src/routes/Dashboard.svelte` and `Location.svelte` change.
- **Tests:** `app/tests/test_panels.py`, `test_cycles.py`, `test_device_settings.py`,
  `test_rename.py`, `web/src/lib/*.test.ts`, and `tests/e2e/test_e2e.py`.
- **Docs:** `config/zbui.example.yaml`, `docs/specs/heater-cycles.md`, `docs/specs/panels.md`,
  `docs/specs/location-panels.md`, `docs/specs/device-settings.md`,
  `docs/specs/derived-humidity.md`, ADR-0014, ADR-0018,
  `docs/architecture.md`, `CHANGELOG.md`, `docs/api/openapi.json`, `config/zbui.schema.json`.

## Behavior

### A designation

A device carries at most one designation: a statement about what it supplies or measures. A
designation has a `kind` and that kind's settings. The one kind is `powered_appliance`:

```yaml
devices:
  greenhouse_plug:
    location: greenhouse
    label: Heater outlet
    designation:
      kind: powered_appliance
      name: Heater
      property: power
      above: 50
```

- `name`: what the appliance is called wherever it appears; trimmed, 1 to 60 characters, no
  control characters.
- `property`: a numeric or binary property the device reports. Binary properties are stored as
  1 and 0.
- `above`: a finite number in the property's stored unit (watts for `power`). The appliance is
  **running** while the device's latest reading of `property` is strictly above it.

Running periods are derived on the server from `readings`, as cycles were (`cycles.load`):
nothing new is stored. A designation stays on a device that is hidden; a hidden device's
designation is never read for a viewer (see "What a panel may read").

### A chart panel

```yaml
panels:
  - kind: chart
    id: greenhouse-temps
    location: greenhouse
    title: Greenhouse temperatures
    settings:
      lines:
        - { device: greenhouse_th, property: temperature }
        - { device: outdoor_th, property: temperature, label: Outdoors }
      shade: [greenhouse_plug]
```

- `lines`: 1 to 16 lines, each a `device` (friendly name or IEEE address in the file, IEEE
  address through the API), a numeric `property` it reports, and an optional `label` (same
  rules as a title). Two lines may not name the same device and property.
- The lines' properties have at most two distinct stored units. The first unit, in line order,
  is drawn on the left axis and the second on the right.
- `shade`: 0 to 8 devices, each one that carries a designation. No device appears twice.
- The chart draws each line over the location page's time range, and shades each `shade`
  device's running periods behind the lines, named by the designation's `name`.

A line with no `label` is named by its device's label; when two lines share a device, each
also names its property ("Greenhouse sensor temperature", "Greenhouse sensor humidity").
Colors come from a fixed palette in line order, distinguishable in light and dark mode; past
the palette's length they repeat with a dashed line.

### What a panel may read

A line or a shade entry is **available** when its device is in Zigbee2MQTT's device list and
not hidden, and, for a shade entry, still carries a designation. A chart panel is available
when at least one line is.

- An unavailable line or shade entry is left out of the chart and of the settings a non-admin
  reads. An admin reads it in settings with `available: false`, so the editor can show it.
- A non-admin reads `settings: null` for an unavailable panel, as for any kind
  (location-panels.md).
- No route, listing or chart response carries data from a hidden device.

### API

Kept from location-panels.md: `GET /panels`, `GET /panels/{id}`, `POST /panels`,
`PUT /panels/{id}`, `DELETE /panels/{id}`, `PUT /locations/{id}/panel-order`, with the same
auth, CSRF, mode (409), 404 and 422 order. Their `kind` is now `chart` and their `settings`
are the chart's.

New: `GET /api/v1/panels/{id}/chart?from=&to=` (viewer). `from` and `to` as for readings
(`query_window`); the window may span up to 366 days. 404 for an unknown or unavailable panel.
It answers:

```json
{
  "panel_id": "greenhouse-temps",
  "from": "...", "to": "...",
  "resolution": "raw",
  "lines": [
    {"device_id": "0x...", "property": "temperature", "label": "Greenhouse sensor",
     "unit": "°C", "axis": "left", "items": [{"ts": "...", "value": 4.2, "min": null,
     "max": null, "count": null}]}
  ],
  "shade": [
    {"device_id": "0x...", "name": "Heater",
     "intervals": [{"start": "...", "end": "...", "ongoing": false}]}
  ]
}
```

- `resolution` is `raw` for a window up to 2 days and `hour` beyond it, for every line, as the
  readings route picks it. Each line holds every point in the window up to 9,000 (a 366-day
  window is 8,784 hours); a raw window past that keeps its first 9,000, as the readings route's
  `limit` does.
- Only available lines and shade entries appear. `axis` is `left` or `right` as "A chart
  panel" says, counted over the available lines.

Removed, with no compatibility path: `GET /panels/{id}/summary`, `GET /panels/{id}/cycles`,
`GET /panels/{id}/cycles/daily`, and the `cycles` kind.

Designations: `PATCH /devices/{id}/settings` gains `designation`, an object as in "A
designation" (with `property` and `above`), `null` to remove it, or omitted to leave it.
`DeviceSettingsOut` and `DeviceOut` gain `designation`, null when there is none. 409 in config
mode, as for `hidden` and `stale_after`.

### Switch

The device settings switch (phase 1) copies each device's `designation` with its `hidden` and
`stale_after`, and copies chart panels from `panels:`, with device references resolved to IEEE
addresses:

- A designation is checked as a write would be; a failure goes in `invalid` as
  `devices.<key>.designation.<field>`.
- A chart line whose device the device list does not hold, or holds hidden, is dropped and
  listed in `unresolved_optional` as `panels.<id>.settings.lines.<n>.device`; likewise a shade
  entry as `panels.<id>.settings.shade.<n>`, and a shade entry whose device carries no
  designation. A panel left with no line is not copied and is listed in `unresolved`.
- A line or shade entry the device list holds but that breaks a rule (a non-numeric property,
  more than two units, too many lines, a duplicate) goes in `invalid`, and nothing is copied.

`holds_setting` counts a designation, and the ignored-config warning after the switch counts
`designation` entries with `hidden` and `stale_after`.

### Rename

`name_refs` lists `panels.<id>.settings.lines.<n>.device` and `panels.<id>.settings.shade.<n>`
for config chart panels that name the device by friendly name, in place of the cycles paths. A
designation lives under `devices.<key>`, which `name_refs` already lists in config mode.

### Storage

Migration `0007_designations` adds a nullable JSON column `device_settings.designation`, and
deletes every `panels` row whose `kind` is `cycles`. Its downgrade drops the column; the deleted
panels do not come back. A config whose `panels:` holds a `kind: cycles` entry, or whose
`devices.<key>` holds a key this spec does not define, fails to load, as any unknown key does.

### Pages

- **Location page:** each chart panel is a section headed by its title, holding the chart. The
  chart is a figure whose caption lists each line's name and unit and each shaded appliance's
  name ("Shaded: Heater running"). An unavailable line or shade entry is not drawn. The page's
  time range applies to every chart on it, as now.
- **Panel editor** (admins, database mode): a chart panel has a title, a list of lines (device,
  property, optional label; add and remove), and a set of appliances to shade, offered from
  visible devices that carry a designation. The kind field offers `chart` only. An unavailable
  line or shade entry shows "(unavailable)" and can be removed.
- **Device page** (admins, database mode): the Device settings section gains "Designation":
  a kind (Powered appliance), a name, a property from those the device reports, and "Running
  above". Save and Remove. In config mode it shows the designation read-only.
- **Dashboard:** no panel summaries. A location heading still links to its page; a location
  with panels and no devices shows its heading alone.
- **Settings:** "Panels without a location" lists chart panels as it listed cycles panels.

## Scope

### In scope

Acceptance criteria:

1. **Designation config.** `devices.<key>.designation` loads as in "A designation"; an unknown
   kind, an empty or over-long name, a non-finite `above`, or an unknown field fails to load.
2. **Designation writes.** `PATCH /devices/{id}/settings` sets, replaces and removes a
   designation; 422 for a property the device does not report or that is not numeric or
   binary, a bad name, or a non-finite `above`; 409 in config mode. The change is audited and
   published as `site`, as `hidden` is.
3. **Running periods.** For a powered appliance, the chart's intervals for a window equal the
   periods its property was strictly above `above`, as `cycles.load` computes them today,
   including a period already running at the window's start and one still running at its end.
4. **Chart config.** A `kind: chart` panel loads as in "A chart panel"; zero lines, more than
   16, a duplicate line, more than two units across lines, more than 8 shade entries, a
   duplicate shade entry, or an unknown field fails to load. The units check runs where the
   device is known (writes and the switch), not at config load.
5. **Chart route.** `GET /panels/{id}/chart` answers as in "API" for raw and hourly windows,
   with left and right axes, labels defaulted as in "A chart panel", and shading per shade
   entry.
6. **Availability.** With one line's device hidden, the chart leaves it out and a non-admin's
   settings omit it; an admin sees it with `available: false`. With every line's device hidden
   the panel is unavailable and the chart route answers 404. A shade entry whose device is
   hidden or has lost its designation is left out. No response carries a hidden device's data.
7. **Panel writes.** `POST` and `PUT /panels` accept chart settings and refuse, with 422 and
   the field path, everything criterion 4 refuses plus: a line's device that is unknown,
   hidden or not in the device list; a property the device does not report or that is not
   numeric; a shade device without a designation. Existing panel refusals (auth, CSRF, 409, 404,
   the 20-per-location cap) hold.
8. **Switch.** As in "Switch": designations and chart panels copied, unresolved lines and shade
   entries dropped and listed, invalid entries refused, in one transaction.
9. **Rename.** `name_refs` lists the chart paths in "Rename".
10. **Storage.** `0007_designations` upgrades and downgrades on SQLite, PostgreSQL and
    TimescaleDB, keeping `device_settings` rows and deleting cycles panels; a test shows both.
11. **Removed.** The cycles kind, its three routes, `CyclesSummaryOut` and the dashboard
    summaries are gone; a `kind: cycles` config panel fails to load; each removed route
    answers 404.
12. **Location page and editor** as in "Pages", including the figure caption and keyboard use
    of the editor's add, remove and save.
13. **Device page** shows and edits a designation as in "Pages".
14. **Accessibility.** WCAG 2.2 AA as CONTRIBUTING.md asks. The chart's lines and shading are
    not told apart by color alone: the caption names each, and the legend marks each line with
    its color and dash and each shaded appliance with its fill.
15. **e2e.** `test_manage_device_settings` becomes: switch; designate the plug a powered
    appliance named Heater on its device page; on the greenhouse page add a chart panel with
    `greenhouse_th` and `outdoor_th` temperatures shading Heater; see a chart whose caption
    names both lines and "Heater running"; hide the plug and see the caption without "Heater
    running"; unhide it; remove the panel.
16. **Docs.** The files in "Problem" under Docs say what replaced cycles; `CHANGELOG.md` tells
    operators to replace a `kind: cycles` panel with a designation and a chart panel before
    upgrading, and that a switched database loses its cycles panels.

### Out of scope

- Moving the chart kind and the powered-appliance type into add-on folders found by
  discovery: issue #76.
- Any calculation on the chart beyond drawing lines and shading (decision 2): no counts,
  durations, statistics or differences.
- A second designation kind, more than one designation per device, and designations on
  anything but a device.
- Alerts that read a designation.
- Reordering a chart's lines in the editor; remove and add instead.
- Converting existing cycles panels into chart panels.

### Deferred

Nothing yet.

### Assumptions

- A panel's lines use at most two units, one on a left axis and one on a right axis.
- A line is named by its device's label unless the panel names it, and its color is picked
  automatically.
- A panel lists which designated appliances it shades, from any visible device.
- At most 16 lines and 8 shade entries per panel: enough for a greenhouse of sensors, and a
  bound on what one chart request reads.
- A device carries at most one designation.
- Removing a designation leaves the panels that shade that device; their shade entry becomes
  unavailable, as a hidden device's does.
- A chart panel is available when at least one line is.
- The chart reloads on a state event from any of its devices at most every 30 seconds, as the
  dashboard summary did, rather than appending each live reading.
- A chart line holds up to 9,000 points rather than the readings route's default 5,000, so a
  1-year window is not cut short; the device page's chart has that defect today (issue #88).
- Cycles panels in a switched database are deleted rather than converted: only a database
  switched since #75 merged can hold one, and converting would invent a designation's name.
- The cycles calculation (`cycles.build`, `cycles.load`) stays as the running-period code;
  `summarize`, `local_days`, `day_stats` and `state_now` go with the routes that used them.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, labels, designation
names, device references, property names, numbers), and path and query parameters from
signed-in viewers. The boundary is the one location-panels.md covers, on new fields.

**What must be refused**, each an acceptance criterion with its test (criteria 1, 2, 4, 6 and
7): a request with no identity assertion; a non-admin write; a write without the CSRF header;
a write in config mode; an unknown panel or designation kind; a line or shade device that is
hidden, unknown or not in the device list; a property of the wrong type; a shade device without
a designation; more than 16 lines, more than 8 shade entries, more than two units, or a
duplicate; a bad name, label or `above`; an unknown field at any level. A hidden device's data
must not leave through the chart route, a listing or a panel's settings (criterion 6). Names,
labels and titles are stored and shown verbatim, never as markup.
