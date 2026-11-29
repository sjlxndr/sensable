# Spec: panels on locations

Status: draft, decisions settled; behavior and criteria to follow. Feature branch
`feature/location-panels`. Follows [ADR-0014](../adr/0014-property-layer-and-built-in-panels.md),
"Where a panel is shown".

## Audience

The owner, who settles the open decisions, and whoever implements and reviews the change. They
take from here where a panel lives, what it may read, and how it is shown.

## Decisions so far

* A panel that combines data from more than one device is shown on its location, not on a
  device page. An admin places it in any location, and it may read data from any visible
  device, wherever that device is (ADR-0014).
* A location panel is shown twice: in full on a new page for its location, and as a short
  summary in that location's group on the dashboard, linking to the full panel (owner,
  2026-11-29).
* By default a location's panels are shown before its devices: on the location page, the panels
  come first and the devices follow; on the dashboard, the summaries sit above the location's
  device cards (owner, 2026-11-29).
* Every panel lives on a location, including one that reads a single device; the device page
  shows no panels. One store, one editor and one set of routes (owner, 2026-11-29).
* Panels are stored as their own list, each naming its location: a top-level `panels:` list in
  `config/zbui.yaml`, and a `panels` table that replaces the `device_settings.panels` column.
  Phase 1's switch (docs/specs/device-settings.md) governs them, as it governs hidden and
  stale-after; `devices.<key>.panels` is removed (owner, 2026-11-29). No stored or configured
  panels exist to move: the owner's config holds none, and the owner's running image was built
  before phase 1, so its database has no `device_settings` table.
* A cycles panel's dashboard summary says whether it is on now and since when, and today's
  times on and total time on, for example "Heater: on now, since 14:02 · 4 times today,
  2 h 10 m" (owner, 2026-11-29).
* The first panel built this way is the greenhouse heater: a cycles panel in `greenhouse` on
  the plug's `power`, compared with `outdoor_th`'s temperature.
