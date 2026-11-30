---
status: accepted
date: 2026-11-27
---

# Two UI layers: automatic property views and a built-in panel registry

## Context and Problem Statement

ADR-0001 makes zbui general purpose: any device Zigbee2MQTT describes gets a page built from
its `exposes` metadata. That floor is thin. Only on/off properties have controls, composite
values are opaque, and anything richer than "a chart per property" needs code written for one
use case, as on/off cycle tracking was (`docs/specs/heater-cycles.md`).

The owner's priority, stated 2026-11-27: the use cases the owner has defined must work well
first. A truly general Zigbee UI is the long-range goal, not the near-term one. The question is
how to grow complete views for specific use cases without each one becoming a one-off, and
without taking on a plugin system before anything needs one.

## Considered Options

* One-off views per use case, wired into the device page directly
* Two layers: automatic property views, plus panels from a built-in registry
* A widget library with externally loaded plugins

## Decision Outcome

Chosen option: "Two layers: automatic property views, plus panels from a built-in registry".

* **Property layer, automatic.** One display and control component per exposes type, chosen
  from Zigbee2MQTT's metadata with no configuration: numeric, binary, enum, text and the
  composite types. This is what ADR-0001's "New device types work without code changes" means
  in the UI.
* **Panel layer, configured.** A panel is a complete view for a use case, combining one or more
  properties, possibly across devices. Each panel kind is a settings model with a `kind`
  discriminator in the site config, server endpoints that do its calculation, and one Svelte
  component that draws the result. Kinds are compiled into the app; there is no runtime
  loading. On/off cycles was the first kind; since
  [docs/specs/chart-panel.md](../specs/chart-panel.md) the one kind is `chart`, which shades
  the running periods of designated appliances behind lines from any devices.
  [ADR-0018](0018-manage-site-config-from-the-zbui-ui.md) (proposed) moves panel settings from
  the site config to the zbui UI; its phase 1 spec, and then
  [docs/specs/location-panels.md](../specs/location-panels.md), say where they are stored and
  validated.
* **Where a panel is shown** (owner, 2026-11-29): a panel that combines data from more than one
  device, such as a cycles panel with a compare device, is shown on its location, not on a
  device page. An admin places a panel in any location, and it may read data from any visible
  device, wherever that device is; there is no location tree rule to satisfy. Every panel lives
  on a location, including one that reads a single device, and the device page shows none.
  This supersedes `docs/specs/panels.md`, which put panels on locations out of scope;
  [docs/specs/location-panels.md](../specs/location-panels.md) moves them.

Rules every panel kind follows:

* **A kind is an add-on; panel support is core** (owner, 2026-11-29). The core owns storage,
  placement, order, the editor shell, the switch and the routes every panel shares. A kind is
  one backend folder and one web folder, found by the core without a registry file to edit:
  the registry is the set of kind folders found. Adding a kind is adding the folders, and
  removing it is deleting them. Core code never names a kind. A kind's tests live in its
  folders, and core tests never use an installed kind, so deleting a kind's folders leaves the
  suite green (owner, 2026-11-29). The chart kind, and the `powered_appliance` designation
  type, move to this shape in #76 ([docs/specs/kind-add-ons.md](../specs/kind-add-ons.md)).
* **Calculation stays on the server.** Anything derived from stored data (counts, durations,
  aggregates, comparisons) comes from the panel's endpoints. A component may do display
  arithmetic, such as a percentage of the shown range, and pick its own request window. Times
  are formatted in `site.timezone`, never the browser's zone.
* **Settings are plain data**, validated by the config schema: no expressions, templates or
  conditions.
* **One shape per kind.** A kind's settings and endpoints change in place, with no
  compatibility layer, until something is deployed that depends on them.

Order of work: the panel registry with cycles as its first kind; then the property layer,
controls first; then further panel kinds as the owner's own use cases need them.

### Consequences

* Good: a new use case is one component, one settings model and its endpoints, with config
  validation and editor completion from `config/zbui.schema.json` at no extra cost.
* Good: the Content Security Policy stays `script-src 'self'` (`app/src/zbui/api/security.py`),
  and no third-party code runs with a viewer's session or an operator's command rights.
* Bad: nobody outside the project can add a panel kind without a code change and a release.
* Neutral: control in the property layer stays behind `features.control` and the operator role
  (ADR-0010).
* Neutral: refines ADR-0001 without replacing it. General-purpose stays the scope; this sets the
  order in which it is reached.

### Confirmation

Each panel kind has a spec under `docs/specs/`. The core is specified in `docs/specs/panels.md`
and `docs/specs/location-panels.md`; how it finds and loads kinds and designation types is
specified by [docs/specs/kind-add-ons.md](../specs/kind-add-ons.md) (#76).

## Pros and Cons of the Options

### One-off views per use case

* Good: the least code for any single use case.
* Bad: each view invents its own config, routes and page wiring; the device page grows a
  special case per use case.

### Two layers with a built-in registry

* Good: complete views for specific use cases, built on one pattern.
* Good: the general-purpose floor improves independently of any one use case.
* Bad: the registry interface is designed from one kind, so the second may reshape it.

### Externally loaded plugins

* Good: others could extend the UI without a release.
* Bad: the plugin interface would be guessed from a single kind.
* Bad: loading code at runtime means loosening the Content Security Policy or adding a second
  build pipeline, and a plugin runs with the viewer's session, which needs its own threat model.
  Reconsider only when someone outside the project asks for it.
