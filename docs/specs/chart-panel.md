# Spec: a chart panel that compares devices, and designations on devices

Status: decisions settled; behavior not yet specified. Feature branch
`feature/chart-panel`. Follows [ADR-0014](../adr/0014-property-layer-and-built-in-panels.md)
and builds on [location-panels.md](location-panels.md).

## Audience

The owner, who settles the decisions below, and whoever writes the behavior and builds it, who
takes the decisions and conflicts from here.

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

## Assumptions

- A panel's lines use at most two units, one on a left axis and one on a right axis.
- A line is named by its device's label unless the panel names it, and its color is picked
  automatically.
- A panel lists which designated appliances it shades, from any visible device.

## Where these conflict with what exists

- [heater-cycles.md](heater-cycles.md), [panels.md](panels.md) and ADR-0014 make cycles the
  first panel kind; decision 6 removes it.
- [location-panels.md](location-panels.md) criterion 16 puts a summary line for each panel on
  the dashboard; decision 6 removes it.
- The cycles view's text names the plug ("On means Greenhouse outlet power above 50 W."), which
  decision 3 says is the wrong subject.
- Issue #76 moves the cycles kind into its own folders; with cycles removed, the chart kind is
  the one that takes that shape. Issue #78 concerns the cycles kind's compare setting, which
  goes with it.
