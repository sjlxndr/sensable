# Spec: a chart panel's readout under the reticle

Status: implemented (PR #380).

**Audience:** whoever implements or reviews the readout on chart panel cards. It says what the
table under a chart shows when the plot is pointed at, which row is bold, and when the reticle
and table go away.

**Where the constraints conflict:**

* The owner asked for "x axis labels and y axis values for all series" at the reticle. In a
  raw window, a chart panel's lines come from different devices that report at different
  times, so at the reticle's time most lines have no point (`align` in
  `web/src/panels/kinds/chart/chartPanel.ts` leaves those `undefined`). A table of one time and
  every line's value there would be mostly blank. So each row shows its own line's point
  nearest the reticle's time, with that point's time: the x label per row (Behavior 2).
* The owner asked that the reticle and table hide "when the focus changes away from the graph".
  The repo's UI rule (WCAG 2.2 AA, CONTRIBUTING) includes SC 1.4.13: content shown on hover must
  stay while the pointer moves onto it. The table sits below the plot, so hiding both when the
  pointer leaves the plot would hide the table on the way to it. Here "the graph" is the chart's
  card (its figure: caption, plot and table): a mouse leaving the card hides both, moving from
  the plot to the table does not (Behavior 4).
* Hiding on a pointer going down outside the card would remove the table, and move the content
  below it up, before the tap that caused it lands, so the tap could hit the wrong element.
  Hiding on a click outside the card happens after the click has landed, and a swipe to scroll
  is not a click. A tap also fires an emulated `mouseleave` on the card, after the finger lifts
  and before the click is hit-tested, so leaving hides the readout for a mouse pointer only
  (`pointerleave` with `pointerType` `mouse`); a touch leaves hiding to the click (Behavior 4).
* docs/specs/chart-panel.md, Assumptions, says "uPlot's own legend is off, so hovering shows no
  values". The caption stays the legend and uPlot's legend stays off; the readout is a
  separate table, which supersedes "shows no values" for chart panels.

## Problem

Pointing at a chart panel's plot (a click or tap, or a mouse over it) draws uPlot's reticle,
but nothing says what value is under it. The only numbers are in the screen-reader text.

## Behavior

Terms: **the plot** is uPlot's drawing area inside the axes (`.u-over`), where the reticle is
drawn; **the card** is the chart's `<figure>` in `web/src/panels/kinds/chart/Full.svelte`.

1. **Where.** Each chart panel (`Full.svelte`, shown by `PanelView.svelte` on the dashboard and
   on a location page) gets a table directly below the plot's x-axis labels, inside the card.
   It is shown only while the reticle is shown.
2. **Rows.** One row per drawn line, in the caption's order. Columns: the line's key (its color
   and dash, as in the caption) and label, the time of its point, and the value with its unit in
   the viewer's temperature unit. The point is the line's point nearest the reticle's time,
   skipping the times the line has no point at (uPlot's cursor with `cursor.hover.prox` set to a
   large finite number, so it compares horizontal distance (`Infinity` would not), so
   `cursor.idxs` is the nearest point in time). The time uses `dateTime` from
   `web/src/lib/format.ts`: the site's time zone and the viewer's clock preference. An hourly
   line's point is an hour's average, timed at its hour; its time reads with "(hourly average)"
   after it. A point whose value is null shows "—" for the value; a line with no point shows "—"
   for both.
3. **Bold.** The row of the line under the reticle is bold. A line is under the reticle when the
   line's value at the reticle's time is within 16 CSS pixels of the reticle vertically. That
   value is interpolated between its two points either side of that time. Where there is no such
   pair (before its first point, after its last, or beside a null, a gap), it is the value of
   the one of those two points that has a value, when that point is within 16 pixels
   horizontally; otherwise the line has none. So a line's end, and a lone reading, can be bold
   under a fingertip. Of the lines whose value is within 16 pixels vertically, the nearest is
   bold; with none, no row is. The bold row is also marked `aria-current`. This is uPlot's
   series focus (`cursor.focus.prox` of 16, with a `focus.dist` that measures to that value),
   with `focus.alpha` of 1, so the lines are drawn as before and none is dimmed.
4. **Hidden.** The reticle and the table are hidden together when a mouse pointer leaves the
   card, when a click lands outside the card (a tap elsewhere on a phone), when the window loses
   focus, and when the page is hidden. Moving the pointer from the plot onto the table leaves
   both shown, the reticle where it was. A resize keeps both, the reticle rescaled.
5. **Redraws.** A redraw (a reload, a theme or unit change) builds a new plot with no reticle.
   While the table is shown, a redraw waits until it is hidden, so a live panel's reload, as
   often as every 30 seconds, does not take the table away while it is read. The table always
   shows the data of the plot drawn.
6. **Shading.** Shaded appliances get no row.

## Scope

### In scope

Acceptance criteria:

1. With the reticle shown, the table shows one row per line in the caption's order, each with
   the line's label, its point's time in the site's time zone and the viewer's clock, and its
   value and unit; an hourly line's time says "(hourly average)" (vitest).
2. A line whose point is null shows "—" for the value, and a line with no point "—" for both
   (vitest).
3. The focused line's row, and only it, is bold and `aria-current`; with no focused line, none
   is (vitest).
4. The plot is built with a large finite `cursor.hover.prox`, `cursor.focus.prox` of 16,
   `focus.alpha` of 1, and a `focus.dist` that uses the value of Behavior 3 (vitest on the
   options).
5. A line's value at a time, per Behavior 3: between two points, at a point, and before the
   first, after the last and beside a null, each within and beyond the horizontal slack (vitest
   on the function).
6. The table is absent before the reticle appears and after the cursor is cleared (vitest).
7. A mouse pointer leaving the card, a click outside the card, a window blur, and the page going
   hidden each move uPlot's cursor off the plot and hide the table; a click inside the card,
   and a touch pointer leaving it, do not (vitest).
8. A reload while the table is shown draws nothing until it is hidden, then draws once
   (vitest).
9. In a real browser against a running stack (e2e, `test_chart_readout_under_the_reticle`), with
   touch: a tap on a chart panel's plot shows the table with the values under the reticle and
   the line under it bold, and a tap elsewhere on a button below the card hides the table and
   the reticle, and the button receives the tap. With a mouse: moving from the plot onto the
   table keeps it, and leaving the card hides it.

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
* uPlot's own `mouseleave` on the plot is unbound (`cursor.bind.mouseleave`), so the card's
  `pointerleave` is what hides the reticle; that is what keeps it while the pointer moves to the
  table.
* The outside click is heard on `document`. iOS Safari is reported not to deliver a tap on an
  element with no click handler as a click there, so on an iPhone a tap on blank space may
  leave the readout shown until a tap on a control, the window losing focus, or the page
  hiding. WebKit on Linux does not show this, and no iPhone was tried.
* Behavior 3 measures vertically at the reticle's time, so a near-vertical step just beside the
  reticle is not bold, and on a raw line denser than a point per pixel the interpolated value
  is one value inside the band uPlot draws for that column.
* While a redraw is held (Behavior 5), the caption and the screen-reader text already follow
  the new data, and a resize paints the new shading on the held plot; the table follows the plot
  drawn. A pointer left resting on the plot, or a display left after one tap, holds the plot's
  redraw until the readout hides.
* A tap can follow a layout change that moved the card, such as another chart's readout hiding;
  uPlot caches where its plot is, so the card's `pointerdown` tells uPlot to measure again
  (`syncRect`). In WebKit with touch, two charts, the reticle landed 77 pixels off the finger
  without it and on the finger with it.
* uPlot calls `focus.dist` only when a line's nearest point has a value, and a null can be the
  nearest point, since uPlot skips only `undefined`; there the line cannot be bold. The chart
  route (`/panels/{panel_id}/chart`) never returns a null value, so neither this nor Behavior
  3's handling beside a null is reached with the chart's data.
