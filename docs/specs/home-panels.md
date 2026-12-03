# Spec: panels on the home page

Status: implemented (PR #130). Builds on [location-panels.md](location-panels.md),
[chart-panel.md](chart-panel.md) and [admin-page.md](admin-page.md), and supersedes their
dashboard bullets and the editor's location rules where this says so.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Operators land here to learn what the home page shows and how to write a
panel with no location in `config/zbui.yaml`.

Conflicts between the stated constraints: none found. Prior rules this reverses, stated here
rather than left standing:

* "Every panel lives on a location", in location-panels.md and in
  [ADR-0014](../adr/0014-property-layer-and-built-in-panels.md), "Where a panel is shown". The
  accepted ADR stays as written, as a record of what was decided then; this spec is where the
  current rule is stated.
* chart-panel.md's "Dashboard: no panel summaries", after which the dashboard drew no panel
  at all; this draws each panel there in full.
* location-panels.md's dashboard bullet, where a location's panel summaries sat above its
  device cards; now its panels replace the cards.
* admin-page.md's "Edit panels" rules about where the select goes when locations are deleted,
  and its "No locations yet." text (see "Panel editor").

## Decisions

The owner, 2026-12-03:

1. **A location with panels shows its panels on the home page, not its devices.** Only a
   location with no panels shows its devices' cards there, as today.
2. **A panel may have no location.** It is shown only on the home page, at the top, in a
   section of its own with no location heading. This is for a panel that compares locations,
   such as a chart of two locations' temperatures.
3. **The editor offers "no location".** Today it always picks a location and offers none.

## What this touches

* Backend: `Panel.location` in `app/src/zbui/config.py`; `Panels.all`, `Panels.of` and
  `Panels.placed` in `app/src/zbui/panels/__init__.py`; `_location`, `_room`, `order_panels`,
  `plan_import`'s per-location count and the start warning in
  `app/src/zbui/device_settings.py`; the `panels` table in `app/src/zbui/storage/tables.py`;
  `PanelIn`, `PanelPutIn`, `PanelOrderIn` and `PanelOut` (fields and descriptions) in
  `app/src/zbui/api/schemas.py`; the panel routes and their descriptions in
  `app/src/zbui/api/routes.py`; new migration `0008_home_panels.py`.
* Web: `Panel.location_id` in `web/src/lib/types.ts`; `panelsOf` and `dashboardGroups` in
  `web/src/lib/locationPanels.ts`; `web/src/routes/Dashboard.svelte` and `Location.svelte`;
  new `web/src/components/PanelView.svelte`; `PanelEditor.svelte`; `UnplacedPanels.svelte`;
  `Full` in `web/src/panels/kind.ts`, `web/src/panels/kinds/chart/Full.svelte` and the test
  kind `web/src/testing/ProbeFull.svelte`.
* Tests: `app/tests/test_panels.py` (core tests with the throwaway kinds, so they survive
  `.github/kind-removal`), `app/tests/test_migrations.py`, `web/src/lib/locationPanels.test.ts`,
  new `web/src/routes/Dashboard.test.ts`, `web/src/components/PanelEditor.test.ts`,
  `UnplacedPanels.test.ts`, `web/src/routes/Admin.test.ts`,
  `web/src/panels/kinds/chart/Full.test.ts`, `tests/e2e/test_e2e.py`.

## Behavior

### A panel with no location

A panel's location may be none. In `config/zbui.yaml`, `location: null`; in the API and the
`panels` table, `location_id` is `null`. Such a panel is a **home panel**. The key stays
required in the file, as `location_id` does in the API, so a forgotten location is an error
rather than a panel that silently moves to the home page.

A home panel is placed (shown somewhere), so it is never listed among the panels with a missing
location, and the start warning about a missing location never names it.

A panel naming a location the layout does not hold is still **unplaced**, as location-panels.md
has it. A home panel and an unplaced panel are different things: one has no location on
purpose, the other names one that is gone or never existed.

### Order and limits

* `GET /panels` lists the home panels first, in their own order, then the location panels
  location by location, then the unplaced ones by id. `GET /panels?location=<id>` is unchanged.
* The home page holds at most 20 panels, as a location does; a 21st is refused with 422 naming
  `location_id`.
* `PUT /panel-order` with `{ids}` orders the home panels, as `PUT /locations/{id}/panel-order`
  orders a location's. Same role, mode, CSRF and validation rules; audited as `panel.order`
  with a null target and `{ids}` as the detail.
* A panel moved to or from the home page goes to the end of where it lands, as a move between
  locations does.

### API

* `PanelIn.location_id` and `PanelPutIn.location_id` are `string | null`, still required. A
  string must name a location in the layout (422 otherwise, as today); `null` makes a home
  panel.
* `PanelOut.location_id` is `string | null`; `placed` is true for a home panel. The
  descriptions of `PanelIn.location_id`, `PanelPutIn.location_id`, `placed`,
  `PanelOrderIn.ids`, and the `GET /panels`, `POST /panels`, `PUT /panels/{id}` and
  `PUT /locations/{id}/panel-order` routes say how a home panel fits.
* What a viewer reads of a home panel follows location-panels.md's "What a panel may read":
  an unavailable home panel answers `settings: null` to anyone but an admin.
* Nothing else in the panel routes changes. `Locations.delete` is unaffected: a home panel
  names no location.

### Switch

The device settings switch copies home panels like any other, and counts them against the
home page's limit of 20: more than 20 home panels in the file puts each in `invalid` as
`panels.<id>.location`.

### Storage

Migration `0008_home_panels` makes `panels.location_id` nullable, with `op.batch_alter_table`
so it runs on SQLite and on TimescaleDB, the two databases the tests run on. Its downgrade
deletes every row whose `location_id` is null, which the older code cannot show, and makes the
column `NOT NULL` again.

### Home page

The page's visually hidden `h1` reads "<site name>: home" rather than "<site name>: devices".
Then, from the top:

1. **Time range.** The 24 h, 7 days, 30 days and 1 year group from `web/src/lib/ranges.ts`,
   shown when the page draws at least one panel, a "not installed" or "unavailable" note
   included, as on the location page, and applied to every panel on the page. It starts on
   24 h.
2. **Home panels**, in order, each drawn through `PanelView` (below), with its title as an
   `h2`. No location heading.
3. **Locations**, in layout order, each under its linked `h2` heading as today. A location
   with any panel shows its panels, each titled by an `h3`, and no device cards. A panel counts
   whether or not it is available or its kind installed: a location whose panels are all
   unavailable shows their notes, and its devices are reached through its heading link. A
   location with no panels shows its device cards, as today. A location with neither is not
   shown.
4. **Other devices**, as today.

"No devices yet" shows only when the page has nothing else to show: no home panel, no location
group and no other devices.

A panel's live reload rules are those chart-panel.md sets on the location page; the home page
draws the same component.

### Location page

Its behavior is unchanged: the location's panels, then all its devices. It draws each panel
through `PanelView` rather than inline; `web/src/routes/Location.test.ts` passes unchanged.

### The kind's view

A kind's `Full` component gains a `level` prop, `2 | 3`, the heading level of its title,
defaulting to 2. The home page passes 3 for a panel inside a location group; the location page
and the home panels pass nothing. `Full` in `web/src/panels/kind.ts`, the chart kind's
`Full.svelte`, the test kind's `ProbeFull.svelte` and kind-add-ons.md's description of `Full`
say so.

What the location page draws for one panel (the `div#panel-<id>` wrapper holding the kind's
`Full`, or the "not installed" or "unavailable" note) moves into one core component,
`web/src/components/PanelView.svelte`, with the same `level` prop, which it passes to `Full`
and uses for the notes' headings. The location page and the home page both draw panels through
it.

### Panel editor (Administration page)

The editor's select and form gain the home page as a place. Each rule below replaces the
admin-page.md rule it names; the rest of admin-page.md's "Edit panels" stands.

* **Options.** The "Show panels of" select gains a first option, "Home page", listing the home
  panels; then every location in the site's order, as today (admin-page.md criterion 5).
* **Start.** "Home page" is the select's start when `?location=` is absent or unknown.
  Arriving with a known `?location=` starts on that location, as today.
* **Locations deleted** (replaces admin-page.md's "The picked location is deleted"): when the
  picked location is deleted, the select moves to "Home page". When the last location is
  deleted, the select shows "Home page" alone. When a location is added, it appears in the
  select. "No locations yet." is no longer shown anywhere in the card.
* **No locations** (replaces admin-page.md's "No locations"): the card shows the select with
  "Home page" alone, its list, form and View link, so home panels can be edited on a site with
  no locations.
* **Config mode** shows the config sentence and nothing else, with or without locations
  (admin-page.md criterion 11's "No locations yet." in config mode never showed, since the
  config sentence takes precedence, and does not show now).
* **Form.** The form's Location field gains a first option, "None (home page)". It defaults to
  the select's choice, as today. The option values distinguish the home page from every
  location id, so a location named "Home page" is not mistaken for it.
* **View link.** With "Home page" picked, it reads "View Home page" and goes to `/`.
* **Saving onto the home page** from a location announces "Saved <title> on Home page."; the
  select follows it, and focus moves to its Edit button, as for any other location.
* **Ordering.** Moving a home panel up or down sends `PUT /panel-order`.

### Panels with a missing location

The Administration section that lists unplaced panels (`UnplacedPanels.svelte`) is renamed
from "Panels without a location" to "Panels with a missing location", since a panel with no
location is now a normal, shown panel, while an unplaced one names a location that was deleted
or that the config never defined. Its explanation and controls are unchanged.

## Scope

### In scope

Acceptance criteria:

Criteria 1, 2, 5 and 6 are tested in `app/tests/test_panels.py`, with the throwaway kinds.

1. **Config.** A panel with `location: null` loads as a home panel; one with no `location`
   key is refused. `config/zbui.schema.json` is regenerated and allows `null`.
2. **Order.** `GET /panels` lists home panels first in their order, then location panels, then
   unplaced ones; a home panel has `location_id: null` and `placed: true`.
3. **Writes and refusals.** In `app/tests/test_panels.py`: `POST /panels` and
   `PUT /panels/{id}` accept `location_id: null`; a move to or from the home page lands at the
   end. Refused, each with its test shown failing with its check removed: a 21st home panel
   (422 naming `location_id`); a body with no `location_id` (422); `PUT /panel-order` without
   identity (401), from a non-admin or without the CSRF header (403), in config mode (409),
   with a list that is not every home panel exactly once (422), or with an unknown field
   (422). `PUT /panel-order` is audited with a null target.
4. **What a viewer reads.** An unavailable home panel answers `settings: null` to a viewer.
5. **Unplaced.** A home panel is never unplaced or in the start warning; a panel naming a
   missing location still is.
6. **Switch.** Copies home panels; more than 20 in the file are each `invalid`.
7. **Storage.** `0008_home_panels` upgrades and downgrades on SQLite and TimescaleDB; the
   downgrade test sees a home panel deleted and a location panel kept.
8. **Home page.** `locationPanels.test.ts` tests the grouping and `Dashboard.test.ts` the page:
   home panels first with no location heading; a location with panels shows panels and no
   device cards, including when every panel is unavailable; a location without panels shows
   its cards; "No devices yet" only when nothing else shows; the time range group only when a
   panel is drawn; the `h1` text; heading levels as in "Home page", for a drawn panel and for
   the "not installed" and "unavailable" notes alike.
9. **The chart kind's heading.** `web/src/panels/kinds/chart/Full.test.ts` asserts an `h2`
   title by default and an `h3` with `level` 3.
10. **Editor.** `PanelEditor.test.ts` covers each bullet under "Panel editor": the options and
    start, a known `?location=` still winning, the select moving to "Home page" when the
    picked or last location is deleted, a site with no locations, "None (home page)" in the
    form, saving onto the home page with its announcement and focus, ordering through
    `PUT /panel-order`, and the View link.
11. **Missing-location section.** Its heading reads "Panels with a missing location";
    `UnplacedPanels.test.ts` gains an assertion of it and `Admin.test.ts`'s two assertions of
    the old text change.
12. **e2e.** In `tests/e2e/test_e2e.py`, while the greenhouse has its config panel:
    `test_login_dashboard_and_live_updates` and `test_pwa_assets_and_service_worker` find the
    greenhouse's chart on the home page instead of the Greenhouse sensor card, and the first
    reaches the sensor through the greenhouse page; `test_manage_device_settings`'s dashboard
    step expects the Greenhouse temperatures panel in the greenhouse group and no device card
    there, checks the plug's card hidden and shown again on the greenhouse page rather than on
    the home page, adds a home panel from the editor, sees it at the top of the home page with
    no location heading, and removes it; `test_pages_load_each_series_once` also checks that the
    home page requests each panel's chart once.
13. **Docs.** `docs/api/openapi.json` regenerated; `config/zbui.example.yaml` comments that
    `location: null` puts a panel on the home page; a `CHANGELOG.md` *Unreleased* line;
    location-panels.md, chart-panel.md and admin-page.md each note where this supersedes them;
    kind-add-ons.md's `Full` line; `docs/architecture.md`'s `panels:` comment ("views on a
    location's page"), its dashboard row, and its `panels` table description.
14. **Accessibility.** WCAG 2.2 AA: one `h1`, heading levels as above, the new options
    labeled by their text.

### Out of scope

* A home panel on any page other than the home page.
* Filtering `GET /panels` to the home panels.
* Showing device status (offline, battery, stale) for a location whose cards the home page no
  longer draws; the alert banner and the location page still show it.
* Choosing per location whether the home page shows panels or devices.
* Moving an unplaced panel onto the home page from the missing-location section; the editor
  cannot reach unplaced panels today either.
* Any change to the location page's behavior.

### Deferred

None yet.

### Assumptions

* `location` stays required in the file and `location_id` in the request bodies, with `null`
  meaning the home page, so an omitted field is an error rather than a home panel.
* The home panels' order route is `PUT /panel-order` rather than a sentinel location id, so no
  location id is reserved.
* One time range for the whole home page, as on a location page, starting at 24 h and not
  remembered between visits.
* The home page draws every location's panels, so it requests one chart per panel on the site
  (at most 20 home panels plus 20 per location), each once on load (criterion 12), with each
  chart's live reload throttled as on the location page. Falsified by the e2e load check
  seeing a chart requested more than once.
* "Home page" is the editor's first option and default because the home panels are drawn
  first.
* A location counts as having panels when any panel is placed on it, available or not,
  because the rule is about panels defined there.
* A heading-level prop on `Full`, rather than the home page wrapping panels differently, keeps
  one component per kind and a correct outline.

## Threat model

**What crosses:** the same request bodies from signed-in admin sessions that
location-panels.md covers, where `location_id` may now be `null`, and one new route,
`PUT /panel-order`, with a list of ids.

**What must be refused**, each in criterion 3 with its test: no identity assertion; a
non-admin; a write without the CSRF header; a write in config mode; a body with no
`location_id`; an order list that is not every home panel exactly once; an unknown field in
the order body; a 21st home panel. A `location_id` string that names no location is refused as
today. No hidden device's data reaches a new place: the home page draws panels through the
same routes and availability rules as the location page, and criterion 4 checks a viewer reads
no settings of an unavailable home panel.

**Scanning.** There is no pull request CI (ADR-0019); `.github/local-suite`, attested before
every merge, runs gitleaks, `pip-audit` and `npm audit`. This change adds no dependency.
