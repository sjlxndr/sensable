# Spec: a chart panel's readout under the reticle

Status: draft.

**Audience:** whoever implements or reviews the readout on chart panel cards. It says what the
table under a chart shows when the plot is pointed at, which row is bold, and when the reticle
and table go away.

**Where the constraints conflict:**

* The owner asked for "x axis labels and y axis values for all series" at the reticle. A chart
  panel's lines come from different devices, which report at different times, so at the
  reticle's time most lines have no reading (`align` in
  `web/src/panels/kinds/chart/chartPanel.ts` leaves those `undefined`). A table of one time
  and every line's value there would be mostly blank. So each row shows its own line's nearest
  reading, with that reading's time: the x label per row (Behavior 2).
* docs/specs/chart-panel.md, Assumptions, says "uPlot's own legend is off, so hovering shows no
  values". The caption stays the legend and uPlot's legend stays off; the readout is a
  separate table, which supersedes "shows no values" for chart panels.

## Problem

Pointing at a chart panel's plot (a click or tap, or a mouse over it) draws uPlot's reticle,
but nothing says what value is under it. The only numbers are in the screen-reader text.

## Behavior

1. **Where.** Each chart panel (`web/src/panels/kinds/chart/Full.svelte`, shown by
   `PanelView.svelte` on the dashboard and on a location page) gets a table directly below the
   plot, under its x-axis labels. It is shown only while the reticle is on the plot.
2. **Rows.** One row per drawn line, in the caption's order. Columns: the line's key (its color
   and dash, as in the caption) and label, the time of its reading, and the value with its
   unit in the viewer's temperature unit. The reading is the line's point nearest the
   reticle's time, as uPlot picks it for its cursor (`cursor.idxs`, which skips the times a
   line has no point at). The time uses `dateTime` from `web/src/lib/format.ts` in the site's
   time zone and clock. A point whose value is null, or a line with no point, shows "—" for
   the value, and for the time when there is no point.
3. **Bold.** The row of the line under the reticle is bold: the line whose reading is nearest
   the reticle vertically, within 16 CSS pixels, as uPlot's series focus picks it
   (`cursor.focus.prox`). No row is bold when no line is that close. The lines are drawn as
   before: the others are not dimmed.
4. **Hidden.** The reticle and the table are hidden when the pointer leaves the plot, when a
   pointer goes down anywhere outside the plot (a tap elsewhere on a phone), when the window
   loses focus, and when the page is hidden. A redraw (a reload, a resize, a theme or unit
   change) leaves neither shown.
5. **Shading.** Shaded appliances get no row.

## Scope

### In scope

Acceptance criteria:

1. With the reticle on the plot, the table shows one row per line in the caption's order, each
   with the line's label, its nearest reading's time, and its value and unit (vitest).
2. A line whose nearest point is null, or which has no point, shows "—" (vitest).
3. The focused line's row, and only it, is bold; with no focused line, none is (vitest).
4. The table is absent before the reticle appears and after the cursor leaves the plot
   (vitest).
5. A pointer down outside the plot, a window blur, and the page going hidden each move uPlot's
   cursor off the plot and hide the table (vitest).
6. In a real browser against a running stack, pointing at a chart panel shows the table with
   the values under the reticle, and clicking elsewhere hides it with the reticle.

### Out of scope

* The device page's charts (`web/src/components/Chart.svelte`), which show uPlot's own live
  legend.
* Driving the reticle from the keyboard. The chart's screen-reader text stays its text
  alternative.
* A row for a shaded appliance's running state at the reticle.

### Deferred

None.

### Assumptions

* Hidden means not rendered, so content below the card moves up when the table goes away.
  Reserving its space would leave a blank band under every chart.
* Each row's time is a full date and time (`dateTime`), since a chart can span days.
* 16 pixels is the focus distance: about a fingertip's half-width on a phone.
* The table is a plain `<table>` with column headers, not a live region: a screen reader cannot
  move the reticle, so announcing its changes would add noise only.
