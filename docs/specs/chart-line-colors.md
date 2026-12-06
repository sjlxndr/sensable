# Spec: choose a chart line's color

Status: implemented (PR #175).

**Audience:** whoever implements or reviews item T3 of
[the configurability plan](../plans/configurability.md). It says what an admin chooses for a
chart panel's line, how it is stored and checked, and how the chart draws it.

**Where the constraints conflict:**

* T3 asks for a color per line, while T2's note requires every color to keep WCAG 2.2 AA
  contrast in both themes. A free color cannot be checked against both themes from one value,
  so the choice is one of the palette's eight colors, each of which already has a light and a
  dark value meeting 3:1 against the surface (`--chart-1` to `--chart-8` in
  `web/src/panels/kinds/chart/chart.css`).
* A chosen color may equal another line's, and the legend marks each line by color and dash
  (docs/specs/chart-panel.md, criterion 14). So a line whose color an earlier drawn line already
  has is dashed, which is today's rule past the eighth line made general (Behavior 4).

## Problem

A chart panel's lines take their colors from the palette in line order (`lineStyle` in
`web/src/panels/kinds/chart/chartPanel.ts`), past the eighth repeating dashed. An admin cannot
give a line a color: reordering lines is the only way to change one, and a line that means
"outside" cannot keep one color across panels.

## Behavior

1. **The setting.** A chart line (`ChartLine`, `ChartLineIn`, `ChartLineOut` in
   `app/src/zbui/panels/kinds/chart/models.py`) gains `color`: null, the color by position as
   today, or a strict integer 1 to 8 (`StrictInt`, so `true`, `"2"` and `2.0` are refused)
   naming a palette color (`--chart-<n>`). It is part of the panel's settings, stored with
   them, so no migration; a stored panel without it reads as null, and a null color is left out
   of what is stored (by `ChartLine`'s own serialization, not a blanket `exclude_none`, which
   would also drop today's `"label": null`), so a panel with no color chosen stores what it
   stores today. A line holding a color is refused by an image older than this change.
   `config/zbui.yaml`'s `panels` accept it too: a bad one fails the config's load as any bad
   panel setting does, and the device-settings switch copies it with the line.
2. **Writing.** `PUT /panels/{id}` and `POST /panels` take `color` per line, omitted meaning
   null. A value that is not null or a strict integer 1 to 8 is refused with 422 by request
   validation, its error's `loc` ending `settings.lines.<n>.color`, nothing written. That
   check is the model's, so it applies to every line, a line the panel already holds (the
   carve-out in `write` in `app/src/zbui/panels/kinds/chart/settings.py`) included; `write`
   carries the color into the stored line.
3. **Reading.** `GET /panels/{id}` answers each line's `color` (`ChartLineOut`), null when by
   position, and `GET /panels/{id}/chart` answers it on each drawn line (`ChartSeriesOut`),
   which is what the chart draws from.
4. **Drawing.** The chart's lines are `GET /panels/{id}/chart`'s, in order, as today. Each
   line's color is its own when set, else the palette color of its index among those lines,
   as today. A line is dashed when an earlier line in that order has the same color, and solid
   otherwise; with no colors chosen this is today's rule, dashed from the ninth line. The
   legend's key for each line shows its color and dash. Two lines past the first with one
   color are drawn alike; the caption names each, and that limit is accepted.
5. **The editor.** In the chart panel's fields (`Fields.svelte` in
   `web/src/panels/kinds/chart/`), each line gains a "Line <n> color" list after its label:
   "Automatic", then the eight colors by name in palette order: Green, Blue, Orange, Purple,
   Gold, Pink, Brown, Teal. Each option's text is its name only; the list has a visible label,
   and the chosen color is shown by a swatch beside the list that is hidden from assistive
   technology, since the name says it. "Automatic" sends null. Saving and refusals work as the
   line's other fields do. A line the panel holds that is shown read-only (unavailable, kept by
   the carve-out) gets no list, and its stored color is sent back unchanged on save. With
   "Automatic" the swatch is not shown, since the color then depends on which lines are drawn.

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

1. A panel written with colors on some lines answers them from `GET /panels/{id}` and
   `GET /panels/{id}/chart`, keeps them across a restart, and answers null for a line without
   one; a stored line with no color holds no `color` key and keeps `"label": null`. Tests in
   `app/src/zbui/panels/kinds/chart/tests/test_chart.py`.
2. `color` 0, 9, `true`, `"2"`, `2.0` and `1.5` are refused with 422 whose error `loc` ends
   `settings.lines.<n>.color`, nothing written, including on a line the panel already holds; 1
   and 8 accepted. Each refusal test fails with the check removed.
3. The switch copies a file line's color; a bad one fails the config's load; the file's JSON
   Schema accepts `color` 1 to 8 and refuses 0, 9 and strings (`make schema`; JSON Schema counts
   `2.0` as an integer, so that one is the loader's to refuse).
4. The line style (`lineStyle` in `chartPanel.ts`, given each drawn line's color in order)
   answers a chosen color, and the position's color otherwise; it dashes a line whose color an
   earlier line has, so with no colors chosen it answers as today, dashed from the ninth. Unit
   tests.
5. The editor: each line's color list offers Automatic and the eight names, shows the stored
   color, sends the chosen color or null, and shows a refusal; a held line's color is sent
   back unchanged. Component tests.
6. e2e: an admin gives a chart line a color, and the legend's key for that line uses it.
7. Docs: CHANGELOG, the plan's T3 row, a superseding note in docs/specs/chart-panel.md that
   covers its sentence on colors in line order and its Assumptions line that a line's color is
   picked automatically, `config/zbui.example.yaml`'s chart line comment,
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
* The hue names describe the light theme's values; the dark theme's are lighter tints, two of
  them shifted (Brown is tan there, Teal cyan).
