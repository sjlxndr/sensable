# Spec: choose a chart line's color

Status: draft.

**Audience:** whoever implements or reviews item T3 of
[the configurability plan](../plans/configurability.md). It says what an admin chooses for a
chart panel's line, how it is stored and checked, and how the chart draws it.

**Where the constraints conflict:**

* T3 asks for a color per line, while T2's note requires every color to keep WCAG 2.2 AA
  contrast in both themes. A free color cannot be checked against both themes from one value,
  so the choice is one of the palette's eight colors, each of which already has a light and a
  dark value meeting 3:1 against the surface (`--chart-1` to `--chart-8` in
  `web/src/panels/kinds/chart/chart.css`).
* A chosen color may equal another line's. The chart already tells lines apart by its legend
  and caption, not by color alone (docs/specs/chart-panel.md, criterion 14), so a repeat is
  allowed.

## Problem

A chart panel's lines take their colors from the palette in line order (`lineStyle` in
`web/src/panels/kinds/chart/chartPanel.ts`), past the eighth repeating dashed. An admin cannot
give a line a color: reordering lines is the only way to change one, and a line that means
"outside" cannot keep one color across panels.

## Behavior

1. **The setting.** A chart line (`ChartLine`, `ChartLineIn`, `ChartLineOut` in
   `app/src/zbui/panels/kinds/chart/models.py`) gains `color`: null, the color by position as
   today, or an integer 1 to 8 naming a palette color (`--chart-<n>`). It is part of the
   panel's settings, stored with them, so no migration. `config/zbui.yaml`'s `panels` accept it
   too, and the device-settings switch copies it with the line.
2. **Writing.** `PUT` and `POST` on panels take `color` per line, omitted meaning null. A
   value that is not an integer 1 to 8 (a boolean, a string, a number out of range) is refused
   with 422 naming `settings.lines.<n>.color`, nothing written. A line held by the panel
   already (the carve-out in `write` in `app/src/zbui/panels/kinds/chart/settings.py`) is
   checked the same way: its color is new input.
3. **Reading.** `GET` on a panel answers each line's `color`, null when by position.
4. **Drawing.** A line with a color is drawn in `--chart-<color>`, solid. A line without one is
   drawn as today: the palette color of its position, dashed from the ninth line on. The
   legend's key for the line shows the same color and dash.
5. **The editor.** In the chart panel's fields (`Fields.svelte` in
   `web/src/panels/kinds/chart/`), each line gains a "Line <n> color" list after its label:
   "Automatic", then the eight colors by name in palette order: Green, Blue, Orange, Purple,
   Gold, Pink, Brown, Teal. Each option's text is its name only; the list has a visible label,
   and the chosen color is shown by a swatch beside the list that is hidden from assistive
   technology, since the name says it. "Automatic" sends null. Saving and refusals work as the
   line's other fields do.

## Threat model

**What crosses the boundary:** panel writes (`POST /panels`, `PUT /panels/{id}`) from signed-in
admins' browsers.

**Refused:** a line's `color` that is not null or an integer 1 to 8: 422, nothing written. The
admin check and every other refusal of a panel write stay as they are.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Behaviors 1 to 5, done when the acceptance criteria pass.

## Acceptance criteria

1. A panel written with colors on some lines answers them on read, keeps them across a restart,
   and answers null for a line without one. Tests in
   `app/src/zbui/panels/kinds/chart/tests/test_chart.py`.
2. `color` 0, 9, `true`, `"2"` and `1.5` are refused with 422 naming the line's `color`, nothing
   written; 1 and 8 accepted. Each refusal test fails with the check removed.
3. The switch copies a file line's color; the file's JSON Schema accepts `color` 1 to 8 and
   refuses others (`make schema`).
4. `lineStyle` answers the chosen color, solid, for a line with one, and today's answer for a
   line without one, including the dash past the eighth. Unit tests.
5. The editor: each line's color list offers Automatic and the eight names, shows the stored
   color, sends the chosen color or null, and shows a refusal. Component tests.
6. e2e: an admin gives a chart line a color, and the legend's key for that line uses it.
7. Docs: CHANGELOG, the plan's T3 row, a superseding note in docs/specs/chart-panel.md where it
   says colors come in line order, `config/zbui.example.yaml`'s chart line comment,
   `config/zbui.schema.json`, `docs/api/openapi.json`, and this spec's Status.

## Out of scope

* Shade colors, which stay by position.
* Colors outside the palette, and per-user colors.
* T2, the site's accent color.

## Deferred

None.

## Assumptions

* A color is named by palette position (1 to 8) rather than by hue name, so a later change to a
  palette value moves every line using it together.
* The hue names describe the light theme's values; the dark theme's are lighter tints of the
  same hues.
