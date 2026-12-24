# Spec: a chart panel that compares devices, and designations on devices

Status: implemented (PR #89). Follows
[ADR-0014](../adr/0014-property-layer-and-built-in-panels.md) and builds on
[location-panels.md](location-panels.md), whose core (placement, order, the editor shell, the
switch, panel-addressed routes) this keeps.

Superseded in part by issue #122 (PR #131): the readings route's `auto` now falls back to
hourly too, past its `limit` raw readings, so the device page's chart is no longer cut short.

Superseded in part by [home-panels.md](home-panels.md): the dashboard (now the home page) draws
the panels of a location that has any in place of its device cards, and panels with no location
at its top.

Superseded in part by [chart-line-colors.md](chart-line-colors.md): a line may have a chosen
palette color, and only a line without one takes its position's color. A line whose color an
earlier line has is dashed, so the Behavior's "Colors come from a fixed palette in line order"
and the Assumptions' automatic color hold for lines with no color chosen.

Superseded in part by [chart-panel-readout.md](chart-panel-readout.md): a table under the plot
shows each line's point at the reticle, so the Assumptions' "hovering shows no values" no longer
holds; uPlot's own legend stays off.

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
- ADR-0014 says core code never names a kind. Until #76 lands, the chart kind and the
  powered-appliance type sit in the core and are named there (decision 9); decision 5's
  modularity is met by #76, not by this change. #76's spec is [kind-add-ons.md](kind-add-ons.md),
  and the chart kind's and powered-appliance type's code has since moved into their folders.
- Issue #76 moves the cycles kind into its own folders; with cycles removed, the chart kind and
  the powered-appliance type are what it moves. Its body names panel kinds only; a comment on
  it adds designation types. Issue #78 concerns the cycles kind's compare setting and closes
  with it; "API" keeps unchanged unavailable entries so the chart kind does not repeat it.
  Issue #18 asks what a second panel kind needs; the chart kind
  replaces the first rather than joining it, so #18 stays open for the next one.
- A database switched under phase 1 can already hold cycles panels. They cannot become chart
  panels without a designation nobody made, so the migration removes them (see "Storage").
- A config that still lists a `kind: cycles` panel stops loading, including on a site whose
  database holds the panels and ignores `panels:`; the operator deletes the entry (see
  "Storage").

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
  `schemas.py`, and a new migration `0007_designations.py`. `app/src/zbui/cycles.py` keeps
  only the running-period code ("Running periods").
- **Web:** `web/src/components/Cycles.svelte`, `DailyChart.svelte` and `PanelSummary.svelte`
  go; `Chart.svelte`'s single-series chart stays for the device page; a new
  `ChartPanel.svelte` draws a chart panel; `PanelEditor.svelte`, `DeviceSettings.svelte`,
  `UnplacedPanels.svelte`, `web/src/lib/panels.ts`, `locationPanels.ts`, `deviceSettings.ts`,
  `types.ts`, `web/src/routes/Dashboard.svelte` and `Location.svelte` change.
- **Tests:** `app/tests/test_panels.py` (chart, designation and migration storage tests, run on
  all three databases), `test_cycles.py` (running periods only), `test_device_settings.py`,
  `test_rename.py`, `web/src/lib/*.test.ts`, and `tests/e2e/test_e2e.py`
  (`test_manage_device_settings` and `test_pages_load_each_series_once`). `test_cycles.py` stays
  in the storage lists in `.github/local-suite` and `AGENTS.md`; no storage test file is added.
- **Docs:** `config/zbui.example.yaml` (also the e2e config: its Heater cycles panel becomes a
  designation on `greenhouse_plug` and a chart panel on `greenhouse_th` and `outdoor_th`),
  `docs/specs/heater-cycles.md`, `docs/specs/panels.md`,
  `docs/specs/location-panels.md`, `docs/specs/device-settings.md`,
  `docs/specs/derived-humidity.md`, ADR-0014, ADR-0016 (its `name_refs` paths), ADR-0018,
  `docs/architecture.md`, `CHANGELOG.md`, `docs/api/openapi.json`, `config/zbui.schema.json`.

## Behavior

### A designation

A device carries at most one designation: a statement about what it supplies or measures (a
powered appliance needs a device that supplies power:
[designation-applies.md](designation-applies.md)). A designation has a `kind` and that kind's
settings. The one kind is `powered_appliance`:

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

A designation stays on a device that is hidden; a hidden device's designation is never read
for a viewer (see "What a panel may read"). The rules that need no device (name, `above`,
unknown fields) are checked at config load; the property's type is checked on writes and the
switch, where the device is known.

#### Running periods

Running periods are derived on the server from `readings`, as cycles were: nothing new is
stored. For a window `[from, to)`:

- A period starts at a reading above `above` that follows one at or below it (or no reading),
  and ends at the next reading at or below it. A period already running at `from` starts at
  `from`; one running at `to` ends at its first reading at or below `above` at or after `to`
  (`cycles.load` does all of this today).
- Each period is clipped to `[from, min(to, now))`, and one clipped to nothing is left out, as
  `cycles.summarize` clips its `intervals`.
- A period with no ending reading is `ongoing`, with `end` the clip's end, unless the last
  reading of the designation's `property` is older than the device's stale-after in effect
  (its own, else `alerts.defaults.stale_after`, else 7 days, `cycles.STATE_WINDOW`); it then
  ends at that last reading and is not ongoing, so an offline plug's last state is not shaded
  up to now. This cut-off is new: cycles had it only in the summary (`cycles.state_now`).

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
- The lines' properties have at most two distinct stored units, counted over every line the
  panel holds, unavailable ones included; a property with no unit counts as one unit of its
  own. The first unit, in line order over every line the panel holds, is drawn on the left
  axis and the second on the right, so hiding a device does not move the other lines between
  axes.
- Temperatures are drawn and labeled in the viewer's temperature unit, as the device page's
  charts are (`convert` and `displayUnit` in `web/src/lib/format.ts`); units are compared as
  stored.
- `shade`: 0 to 8 devices, each one that carries a designation. No device appears twice.
- `lines.<n>` and `shade.<n>` in field paths count from 0.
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
- In config mode the rules that need a device are applied when the panel is read, not at load:
  a line is also unavailable when its device does not report the property as numeric, when its
  unit is a third distinct one (counted in line order), or when it repeats an earlier line once
  both resolve to the same device; a shade entry is also unavailable when it repeats an earlier
  one once resolved. An admin reads a device reference as the IEEE address when it names a
  known device, hidden or outside the device list included, and as written only when it names
  none, as location-panels.md has it.

### API

Kept from location-panels.md: `GET /panels`, `GET /panels/{id}`, `POST /panels`,
`PUT /panels/{id}`, `DELETE /panels/{id}`, `PUT /locations/{id}/panel-order`, with the same
auth, CSRF, mode (409), 404 and 422 order. Their `kind` is now `chart` and their `settings`
are the chart's.

A write refuses a line or shade entry that is not available, with one exception: `PUT` keeps
an entry equal to one the panel already holds (same device and property, or same device), even
while it is unavailable. So an admin can retitle a panel whose sensor is hidden without losing
the line, and the editor sends unavailable entries back as they were.

New: `GET /api/v1/panels/{id}/chart?from=&to=` (viewer). `from` and `to` as for readings
(`query_window`); the window may span up to 366 days. 404 for an unknown or unavailable panel.
It answers:

```json
{
  "panel_id": "greenhouse-temps",
  "from": "...", "to": "...",
  "lines": [
    {"device_id": "0x...", "property": "temperature", "label": "Greenhouse sensor",
     "unit": "°C", "axis": "left", "resolution": "raw",
     "items": [{"ts": "...", "value": 4.2, "min": null, "max": null, "count": null}]}
  ],
  "shade": [
    {"device_id": "0x...", "name": "Heater",
     "intervals": [{"start": "...", "end": "...", "ongoing": false}]}
  ]
}
```

- Each line's `resolution` is `raw` for a window up to 2 days and `hour` beyond it, as the
  readings route picks it, except that a line with more than 9,000 raw readings in a window up
  to 2 days is answered `hour`, and so is one whose raw readings there were pruned while their
  hourly averages remain ([pruned-raw-window.md](pruned-raw-window.md)). So no line is cut
  short: a 366-day window is 8,784 hours.
- Only available lines and shade entries appear. `axis` is `left` or `right` as "A chart
  panel" says.
- 422 for `from` or `to` without a UTC offset, `from` not before `to`, or a window over 366
  days.

Removed, with no compatibility path: `GET /panels/{id}/summary`, `GET /panels/{id}/cycles`,
`GET /panels/{id}/cycles/daily`, and the `cycles` kind.

Designations: `PATCH /devices/{id}/settings` gains `designation`, an object as in "A
designation" (with `property` and `above`), `null` to remove it, or omitted to leave it.
`DeviceSettingsOut` and `DeviceOut` gain `designation`, null when there is none. The route's
auth (admin), CSRF and 409 in config mode hold for it as for `hidden` and `stale_after`.

### Switch

The device settings switch (phase 1) copies each device's `designation` with its `hidden` and
`stale_after`, and copies chart panels from `panels:`, with device references resolved to IEEE
addresses:

- A designation is checked as a write would be; a failure goes in `invalid` as
  `devices.<key>.designation.<field>`.
- A line or shade entry whose device the device list holds is copied, hidden or not, as
  location-panels.md copies a panel whose device the config hides: it is unavailable until the
  device is unhidden. A shade entry whose device carries no designation is copied too, and is
  unavailable until it gets one.
- A chart line whose device the device list does not hold is dropped and listed in
  `unresolved_optional` as `panels.<id>.settings.lines.<n>.device`; likewise a shade entry as
  `panels.<id>.settings.shade.<n>`. A panel left with no line is not copied and is listed in
  `unresolved`.
- A copied line or shade entry that breaks a rule (a non-numeric property, more than two units,
  a duplicate once resolved) goes in `invalid`, and nothing is copied.

`holds_setting` counts a designation, and the ignored-config warning after the switch counts
`designation` entries with `hidden` and `stale_after`.

### Rename

`name_refs` lists `panels.<id>.settings.lines.<n>.device` and `panels.<id>.settings.shade.<n>`
for config chart panels that name the device by friendly name, in place of the cycles paths. A
designation lives under `devices.<key>`, which `name_refs` already lists in config mode.

### Storage

Migration `0007_designations` adds a nullable JSON column `device_settings.designation`, and
deletes every `panels` row whose `kind` is `cycles`. Its downgrade drops the column and deletes
every `panels` row whose `kind` is `chart`, which the older code cannot read; the deleted panels
of either kind do not come back. A config whose `panels:` holds a `kind: cycles` entry, or whose
`devices.<key>` holds a key this spec does not define, fails to load, as any unknown key does.
That holds after the switch too, when `panels:` is otherwise ignored.

### Pages

- **Location page:** each chart panel is a section headed by its title, holding the chart. The
  chart is a figure whose caption lists each line's name and unit and each shaded appliance's
  name ("Shaded: Heater running"). An unavailable line or shade entry is not drawn. The page's
  time range applies to every chart on it, as now. A chart reloads on a state event from any
  of its devices at most every 30 seconds, when the panel list is reloaded (which a `site`
  event does), and on reconnect, as `PanelSummary.svelte` does today.
- **Panel editor** (admins, database mode): a chart panel has a title, a list of lines (device,
  property, optional label; add and remove), and a set of appliances to shade, offered from
  visible devices that carry a designation. The kind field offers `chart` only. An unavailable
  line or shade entry shows "(unavailable)", is sent back unchanged on save, and can be
  removed.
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
   kind, an empty, over-long or control-character name, a non-finite `above`, or an unknown
   field fails to load.
2. **Designation writes.** `PATCH /devices/{id}/settings` sets, replaces and removes a
   designation; 422 for an unknown kind, an unknown field, a property the device does not
   report or that is not numeric or binary, a bad name, or a non-finite `above`; 403 for a
   non-admin, 403 without the CSRF header, 401 with no identity assertion, 409 in config
   mode. The change is audited and published as `site`, as `hidden` is.
3. **Running periods** as in "Running periods": a period running at the window's start, one
   running at its end, one clipped by now, an ongoing one, and one ended at a stale device's
   last reading.
4. **Chart config.** A `kind: chart` panel loads as in "A chart panel"; zero lines, more than
   16, a duplicate line (as written), more than 8 shade entries, a duplicate shade entry (as
   written), a bad label, or an unknown field fails to load. Units are not checked at load.
5. **Chart route.** `GET /panels/{id}/chart` answers as in "API" for raw and hourly windows,
   a raw window falling back to hourly past 9,000 readings, left and right axes, labels
   defaulted as in "A chart panel", and shading per shade entry; 422 for each refusal "API"
   lists for `from` and `to`; 404 for an unknown or unavailable panel; 401 with no identity
   assertion.
6. **Availability.** With one line's device hidden, the chart leaves it out and a non-admin's
   settings omit it; an admin sees it with `available: false`, and the other lines keep their
   axes. With every line's device hidden the panel is unavailable and the chart route answers
   404. A shade entry whose device is hidden or has lost its designation is left out. In
   config mode, a line with a missing or non-numeric property, a third unit, or a resolved
   duplicate is left out. No response carries a hidden device's data.
7. **Panel writes.** `POST` and `PUT /panels` accept chart settings and refuse, with 422 and
   the field path, everything criterion 4 refuses plus: a line or shade device that is unknown,
   hidden or not in the device list; a property the device does not report or that is not
   numeric; more than two units; a shade device without a designation. `PUT` keeps an
   unchanged unavailable entry as "API" says. `POST` with a `kind` other than `chart`,
   `cycles` included, is 422. Existing panel refusals (401, 403, CSRF, 409, 404, the
   20-per-location cap) hold.
8. **Switch.** As in "Switch": designations and chart panels copied, entries on hidden or
   undesignated devices copied as unavailable, unresolved lines and shade entries dropped and
   listed, invalid entries refused, in one transaction.
9. **Rename.** `name_refs` lists the chart paths in "Rename".
10. **Storage.** `0007_designations` upgrades and downgrades on SQLite, PostgreSQL and
    TimescaleDB: the upgrade keeps `device_settings` rows and deletes cycles panels, the
    downgrade keeps them and deletes chart panels; a test shows each.
11. **Removed.** The cycles kind, its three routes, `CyclesSummaryOut` and the dashboard
    summaries are gone; a `kind: cycles` config panel fails to load; each removed route
    answers 404.
12. **Pages** as in "Pages": the location page with its figure caption, the editor with
    keyboard use of its add, remove and save, a dashboard with no panel summaries where a
    location holding only panels shows its heading, and unplaced chart panels on Settings.
13. **Device page** shows and edits a designation as in "Pages".
14. **Accessibility.** The chart's lines and shading are not told apart by color alone: the
    caption names each, and the legend marks each line with its color and dash and each shaded
    appliance with its fill. The editor's and device page's new fields have labels, and their
    errors are announced, as the existing panel editor's are (checked by the e2e run). The rest
    of WCAG 2.2 AA (focus, contrast in both themes, 44 px targets) is checked by hand, as
    CONTRIBUTING.md asks.
15. **e2e.** The example config's chart panel and Heater designation are copied by the switch,
    so `test_manage_device_settings` becomes: switch (the dialog still counts 1 panel); on the
    plug's device page rename its designation to "Space heater"; on the greenhouse page see the
    example chart's caption name both temperature lines and "Space heater running"; add a
    second chart panel, "Greenhouse humidity", with `greenhouse_th` humidity shading the plug;
    hide the plug and see neither caption name "Space heater running"; unhide it; remove the
    added panel. Its docstring is updated to match. `test_pages_load_each_series_once` asserts
    the greenhouse page requests each chart panel's `/chart` once and no `/readings`, and a
    device page its `/readings` once each, replacing the `/cycles` assertions.
16. **Docs.** The files in "Problem" under Docs say what replaced cycles; `CHANGELOG.md` tells
    operators to delete every `kind: cycles` entry from `panels:` before upgrading (replacing it
    with a designation and a chart panel if the site has not switched), and that a switched
    database loses its cycles panels.

### Out of scope

- Moving the chart kind and the powered-appliance type into add-on folders found by
  discovery: issue #76, [kind-add-ons.md](kind-add-ons.md).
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
- The chart reloads rather than appending each live reading, as the dashboard summary did.
- A line past 9,000 raw readings in a short window falls back to hourly rather than being cut
  short or growing without bound; the device page's chart is cut short today (issue #88).
- The chart route allows 366 days with shading, where the cycles route allowed 31 days with
  intervals. Shading scans every reading of each shade property in the window, as
  `/cycles/daily?days=365` already did for one device. Falsified by a 366-day chart with 8
  shade entries on the real plug's data taking more than about a second on SQLite or
  compressed TimescaleDB chunks, or answering more intervals than the page draws smoothly.
- Cycles panels in a switched database are deleted rather than converted: converting would
  invent a designation's name.
- The cycles calculation (`cycles.build`, `cycles.load`, `summarize`'s clipping and
  `STATE_WINDOW`) stays as the running-period code; the counts, `local_days`, `day_stats` and
  `state_now` go with the routes that used them.
- An ongoing period stops at a stale device's last reading, where the cycles view drew it up
  to now; an offline plug is not known to be running.
- A database only gained cycles panels by a switch after #75 merged (2026-11-30 UTC), and
  `0006_panels` copied none from an older column. Falsified by
  `SELECT count(*) FROM panels WHERE kind = 'cycles'` on a site holding panels the owner wants
  kept; the CHANGELOG line is their warning.
- A line whose device reference names no known device has no known unit, so it is not counted
  toward the two units.
- The switch lists a panel none of whose lines resolve as `panels.<id>.settings.lines` in
  `unresolved`, and does not count a panel with an `invalid` entry in `panels`.
- An admin reads a shade entry's `name` as its device's designation name, hidden or outside the
  device list included, and null when the device has none or is unknown.
- `GET /panels/{id}/chart` answers an unavailable panel 404 "panel's devices are unavailable",
  as the cycles routes answered "panel's device is unavailable".
- The text rules (`trim`, the control-character pattern, the 1 to 60 character check) move from
  `naming.py` to a new `text.py`, so `config.py` can apply them to labels and names.
- The chart's figure caption is its legend: a colored, dashed-when-repeated key per line and a
  fill swatch per appliance. uPlot's own legend is off, so hovering shows no values.
- The palette has 8 line colors and 4 shade fills (`--chart-1` to `--chart-8`,
  `--chart-shade-1` to `-4` in `web/src/app.css`); each appliance also gets its own strip lane
  along the plot's bottom, so overlapping periods stay apart past the fourth fill.
- The device page shows a designation to every reader as an "Appliance" row under Device; the
  settings editor below it is the admin's way to change it. That row is the read-only view in
  config mode.
- The panel editor shows the kind field only while adding, since `PUT` keeps the kind.
- With the dashboard's panel links gone, the location page no longer moves focus to a
  `#panel-<id>` target, and the router drops its `hash` state.
- The device page's designation fields reset only when the stored designation, or the first
  property they offer, changes; not on every reload of the device list, so a `site` event or
  reconnect leaves an edit in progress. The Stale after field still resets on every reload
  (#93).
- The chart's text alternative, for screen readers, says what it draws and computes nothing
  (decision 2): each line's latest reading and its time, and each appliance's running periods
  as start and end times.
- Two lines "share a device" when both are in the answer, so a line that is unavailable to the
  reader does not add the property to its neighbor's name; counting it would show that a
  hidden line exists.
- `settings.shade` may be left out of `POST` and `PUT`, meaning none, as in the config.
- A designation removed after the switch is stored as SQL NULL, as migration 0007 leaves rows
  that never had one, not as JSON `null`.

## Threat model

**What crosses:** request bodies from signed-in admin sessions (titles, labels, designation
names, device references, property names, numbers), and path and query parameters from
signed-in viewers. The boundary is the one location-panels.md covers, on new fields.

**What must be refused**, each an acceptance criterion with its test (criteria 1, 2, 4, 5, 6,
7 and 11): a request with no identity assertion; a non-admin write; a write without the CSRF
header; a write in config mode; an unknown panel or designation kind; a new line or shade
device that is hidden, unknown or not in the device list; a property of the wrong type; a new
shade device without a designation; more than 16 lines, more than 8 shade entries, more than
two units, or a duplicate; a bad name, label or `above`; an unknown field at any level; a chart
window without a UTC offset, reversed, or over 366 days. A hidden device's data must not leave
through the chart route, a listing or a panel's settings (criterion 6). Names, labels and titles
are stored and shown verbatim, never as markup.

**Scanning:** `.github/local-suite` runs `pip-audit`, `npm audit --audit-level=high` and
gitleaks, and this change adds no dependency.
