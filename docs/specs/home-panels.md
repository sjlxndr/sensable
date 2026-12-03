# Spec: panels on the home page

Status: draft. Builds on [location-panels.md](location-panels.md),
[chart-panel.md](chart-panel.md) and [admin-page.md](admin-page.md), and supersedes their
dashboard bullet and the editor's location rules where this says so.

## Audience

Whoever builds the change, who takes the behavior and the acceptance criteria from here, and
the gate reviewer. Operators land here to learn what the home page shows and how to write a
panel with no location in `config/zbui.yaml`.

Conflicts between the stated constraints: none found. location-panels.md's rule that "every
panel lives on a location" is the one prior rule this reverses, and this spec says so rather
than leaving both standing.

## Decisions

The owner, 2026-12-03:

1. **A location with panels shows its panels on the home page, not its devices.** Only a
   location with no panels shows its devices' cards there, as today.
2. **A panel may have no location.** It is shown only on the home page, at the top, in a
   section of its own with no location heading. This is for a panel that compares locations,
   such as a chart of two locations' temperatures.
3. **The editor offers "no location".** Today it always picks a location and offers none.

## Behavior

### A panel with no location

A panel's location is optional. In `config/zbui.yaml`, `location` may be left out or set to
`null`; in the API and the `panels` table, `location_id` is `null`. Such a panel is a **home
panel**. It is placed (shown somewhere), so it is never listed among the panels whose location
is gone, and the start warning about a missing location never names it.

A panel naming a location the layout does not hold is still **unplaced**, as location-panels.md
has it. A home panel and an unplaced panel are different things: one has no location on
purpose, the other names one that is gone.

### Order and limits

* `GET /panels` lists the home panels first, in their own order, then the location panels
  location by location, then the unplaced ones by id. `GET /panels?location=<id>` is unchanged.
* The home page holds at most 20 panels, as a location does.
* `PUT /panel-order` with `{ids}` orders the home panels, as `PUT /locations/{id}/panel-order`
  orders a location's. Same role, mode, CSRF and validation rules; audited as `panel.order`
  with a null target and `{ids}` as the detail.
* A panel moved to or from the home page goes to the end of where it lands, as a move between
  locations does.

### API

* `PanelIn.location_id` and `PanelPutIn.location_id` are `string | null`, still required. A
  string must name a location in the layout (422 otherwise, as today); `null` makes a home
  panel.
* `PanelOut.location_id` is `string | null`; `placed` is true for a home panel.
* Nothing else in the panel routes changes. `Locations.delete` is unaffected: a home panel
  names no location.

### Switch

The device settings switch copies home panels like any other, and counts them against the
home page's limit of 20: more than 20 home panels in the file puts each in `invalid` as
`panels.<id>.location`.

### Storage

Migration `0008_home_panels` makes `panels.location_id` nullable, with `op.batch_alter_table`
so it runs on SQLite, PostgreSQL and TimescaleDB. Its downgrade deletes every row whose
`location_id` is null, which the older code cannot show, and makes the column `NOT NULL` again.

### Home page

From the top:

1. **Time range.** The 24 h, 7 days, 30 days and 1 year group from `web/src/lib/ranges.ts`,
   shown when the page draws at least one panel, and applied to every panel on the page. It
   starts on 24 h.
2. **Home panels**, in order, each drawn as the location page draws a panel (its kind's view,
   or the "not installed" or "unavailable" note), with its title as an `h2`. No location
   heading.
3. **Locations**, in layout order, each under its linked `h2` heading as today. A location
   with panels shows its panels, each titled by an `h3`, and no device cards. A location with
   no panels shows its device cards, as today. A location with neither is not shown.
4. **Other devices**, as today.

"No devices yet" shows only when the page has nothing else to show: no home panel, no location
group and no other devices.

A panel's live reload rules are those chart-panel.md sets on the location page; the home page
draws the same component.

### Location page

Unchanged: the location's panels, then all its devices.

### Panel editor (Administration page)

* The "Show panels of" select gains a first option, "Home page", listing the home panels. It
  is the select's start when `?location=` is absent or unknown. Arriving with a known
  `?location=` starts on that location, as admin-page.md has it.
* With no locations the card shows the select with "Home page" alone, so home panels can be
  edited on a site with no locations. "No locations yet." is no longer shown anywhere in the
  card.
* The form's Location field gains a first option, "None (home page)". It defaults to the
  select's choice, as today.
* With "Home page" picked, the View link reads "View Home page" and goes to `/`.
* Saving a panel onto the home page from a location announces "Saved <title> on Home page.";
  the select follows it, and focus moves to its Edit button, as for any other location.
* Moving a home panel up or down sends `PUT /panel-order`.
* Everything else in admin-page.md's "Edit panels" stands.

### Panels whose location is gone

The Administration section that lists unplaced panels (`UnplacedPanels.svelte`) is renamed
from "Panels without a location" to "Panels with a missing location", since a panel with no
location is now a normal, shown panel, while an unplaced one names a location that was deleted
or that the config never defined. Its explanation and controls are unchanged.

### The kind's view

A kind's `Full` component gains a `level` prop, `2 | 3`, the heading level of its title,
defaulting to 2. The home page passes 3 for a panel inside a location group; the location page
and the home panels pass nothing. kind-add-ons.md's description of `Full` says so.

What the location page draws for one panel (the kind's `Full`, or the "not installed" or
"unavailable" note) moves into one core component, `web/src/components/PanelView.svelte`, with
the same `level` prop, which it passes to `Full` and uses for the notes' headings. The location
page and the home page both draw panels through it.

## Scope

### In scope

Acceptance criteria:

1. **Config.** A panel with no `location`, or `location: null`, loads as a home panel;
   `config/zbui.schema.json` is regenerated and allows both.
2. **Order.** `GET /panels` lists home panels first in their order, then location panels, then
   unplaced ones; a home panel has `location_id: null` and `placed: true`.
3. **Writes.** `POST /panels` and `PUT /panels/{id}` accept `location_id: null`; a move to or
   from the home page lands at the end. A 21st home panel is refused with 422 naming
   `location_id`. `PUT /panel-order` orders the home panels, is audited with a null target,
   and is refused as the location route is: 401 without identity, 403 for a non-admin or
   without the CSRF header, 409 in config mode, 422 for a list that is not every home panel
   exactly once.
4. **Unplaced.** A home panel is never in the unplaced list or the start warning; a panel
   naming a deleted location still is.
5. **Switch.** Copies home panels; more than 20 in the file are each `invalid`.
6. **Storage.** `0008_home_panels` upgrades and downgrades on all three databases; the
   downgrade test sees a home panel deleted and a location panel kept.
7. **Home page.** A unit test of the grouping function and a component test of the page
   cover: home panels first with no location heading; a location with panels shows panels and
   no device cards; a location without panels shows its cards; "No devices yet" only when
   nothing else shows; the time range group only when a panel is drawn; heading levels as in
   "Home page", for a drawn panel and for the "not installed" and "unavailable" notes alike.
8. **Editor.** `PanelEditor.test.ts` covers "Home page" as the first option and default start,
   a known `?location=` still winning, the form's "None (home page)", saving onto the home
   page with its announcement and focus, ordering through `PUT /panel-order`, the View link,
   and a site with no locations, which shows the select with "Home page" alone and no "No
   locations yet.".
9. **Unplaced section** heading reads "Panels with a missing location";
   `UnplacedPanels.test.ts` and `web/src/routes/Admin.test.ts` assert the new text.
10. **e2e.** The dashboard test no longer expects the Greenhouse sensor card on the home page
    while the greenhouse has a panel; it finds the greenhouse's chart there instead, and
    reaches the sensor through the greenhouse page. `test_manage_device_settings` adds a home
    panel from the editor, sees it at the top of the home page with no location heading, and
    removes it.
11. **Docs.** `docs/api/openapi.json` regenerated; `config/zbui.example.yaml` comments that
    `location` may be left out; `CHANGELOG.md` *Unreleased* line; location-panels.md,
    chart-panel.md and admin-page.md note where this supersedes them; kind-add-ons.md's `Full`
    line; `docs/architecture.md` where it describes the dashboard.
12. **Accessibility.** WCAG 2.2 AA: one `h1`, heading levels as above, the new options
    labeled by their text.

### Out of scope

* A home panel on any page other than the home page.
* Filtering `GET /panels` to the home panels.
* Showing device status (offline, battery, stale) for a location whose cards the home page no
  longer draws; the alert banner and the location page still show it.
* Choosing per location whether the home page shows panels or devices.
* Moving an unplaced panel onto the home page from the unplaced section; the editor cannot
  reach unplaced panels today either.

### Deferred

None yet.

### Assumptions

* `location_id` stays required in the request bodies, with `null` meaning the home page, so an
  omitted field is still a 422 rather than silently making a home panel.
* The home panels' order route is `PUT /panel-order` rather than a sentinel location id, so no
  location id is reserved.
* One time range for the whole home page, as on a location page, starting at 24 h and not
  remembered between visits.
* The home page draws every location's panels, so it requests one chart per panel on the site;
  falsified by the home page loading noticeably slower than a location page with the same
  panels.
* "Home page" is the editor's first option and default because the home panels are drawn
  first.
* A heading-level prop on `Full`, rather than the home page wrapping panels differently, keeps
  one component per kind and a correct outline.

## Threat model

**What crosses:** the same request bodies from signed-in admin sessions that
location-panels.md covers, where `location_id` may now be `null`, and one new route,
`PUT /panel-order`, with a list of ids.

**What must be refused**, each in criterion 3 with its test: no identity assertion; a
non-admin; a write without the CSRF header; a write in config mode; an order list that is not
every home panel exactly once; a 21st home panel. A `location_id` string that names no
location is refused as today. No hidden device's data reaches a new place: the home page draws
panels through the same routes and the same availability rules as the location page.
