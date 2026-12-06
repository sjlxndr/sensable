---
status: accepted
date: 2026-11-28
---

# Manage locations from the zbui UI, stored in zbui's database

Amended by [docs/specs/alerts-unplaced-devices.md](../specs/alerts-unplaced-devices.md),
Behavior 2: a change that leaves a device in Zigbee2MQTT's list with no location ends that
device's alerts silently, with no `resolved` event, as it raises none until it is placed.
Criterion 12 and the stranded-alert decision below still hold for a device the change moves to
another location.

## Audience

Whoever implements this feature, who uses it as the spec, and admins arranging the dashboard.
Operators editing `config/zbui.yaml` land here to learn why its `locations` and device locations
stop setting the dashboard after the switch, and what the `locations` ids are still for.

## Context and Problem Statement

Locations group devices on the dashboard, appear on every device in the API, scope alert rules
(a rule matching a location also covers its children) and let a user mute push notifications for
a location. Today they come only from `config/zbui.yaml`: the `locations` list, and
`devices.<key>.location` for each device. A device with no location is shown under the fixed
heading "Other devices". Changing any of it means editing the file and restarting the app, since
the app reads the file only at start and mounts it read-only.

The requirement as stated by the owner: rename a location, move devices between locations and
the like from the zbui UI, with the data in zbui's database. The YAML keeps its place as the
initial configuration: once the stack is up, a switch writes every seeded item to the database,
along with every change after it, and zbui runs from the database from then on.

Where locations are read today:

* `device_out` and `get_site` in `app/src/zbui/api/routes.py` (`DeviceOut.location`,
  `SiteOut.locations`), and the `location` filter on `GET /devices`.
* `AlertEngine` in `app/src/zbui/alerts.py`: `rules_for`, which reads the device's
  `override().location`, with `_loc_parent` and `_ancestors` for rule matching,
  `_label` for the location name carried on each alert event and on each active alert
  (`AlertOut.location`). `_loc_parent` is built once, in `__init__`.
* `Notifier` in `app/src/zbui/push.py`: `_loc_ids`, built once in `__init__`, maps the event's
  location *name* back to an id to check `muted_locations`.
* `SiteConfig._refs` in `app/src/zbui/config.py` refuses, at load, a location `parent`, a
  `devices.<key>.location` or an `alerts.rules[].match.location` that names an unknown id.
* `web/src/routes/Dashboard.svelte` groups by location in `SiteOut.locations` order.

## Decision Drivers

* One place holds locations at any time, so an admin never edits something that has stopped
  taking effect without being told.
* An existing install keeps working unchanged until an admin switches.
* ADR-0016 named a second store beside the config as a cost when it rejected database labels.
  Locations are a different store, but the same kind of split, so the switch is explicit and
  one-way rather than a merge of two live sources.

### Where these conflict

* **The YAML stays, but stops setting locations.** After the switch, the names, parents and
  order in the file's `locations`, and every `devices.<key>.location`, stop taking effect; the
  `locations` ids still declare what alert rules may name (next bullet). Refusing a file that
  still holds them would force an edit on every install that switches; ignoring them silently
  would hide a dead edit. The app logs a warning at start. (The Locations section said so too
  until the owner removed that text on 2026-12-05.)
* **Config alert rules name locations, and after the switch the UI owns them.**
  `alerts.rules[].match.location` stays in the YAML. `SiteConfig._refs` keeps checking it against
  the YAML's own `locations`, because `./zbui check` and the setup that `./zbui up` runs both load
  the file without the database, and moving the check to app start would turn a typo refused at
  setup into a container restarting in a loop. So after the switch the YAML's `locations` still
  declares the ids its rules may name, and is otherwise not read: to write a rule for a location
  created in the UI, the operator also lists that id in the YAML; the Locations section shows each
  location's id next to its name. At app start in database mode, a rule naming an id the database
  lacks is logged as an error and matches no device until a location with that id exists; stopping
  the app instead would bring back the restart loop.
* **A UI delete can break a config rule.** Deleting a location that a config rule matches would
  make the next start fail. The delete is refused while a rule names it.
* **Moving a device can strand an alert.** `rules_for` decides which rules are evaluated for a
  device, but `tick` keeps acting on an `alert_state` row for a rule that no longer covers the
  device: a firing one keeps sending reminders and never resolves, and a pending one still fires
  once its hold time passes. A config edit had the same flaw at restart; a move in the UI makes it
  routine, so a change that takes a device out of a rule's scope resolves that alert.
* **Renaming a location breaks push muting by name.** `Notifier` maps the event's location name
  back to an id, which a rename made while the app runs would break. Alert events carry the
  location id as well, and muting uses the id.
* **Config keys name devices by friendly name or IEEE address; the database keys by device id.**
  The switch resolves each device's effective location the way `Device.override` does today,
  for every device in Zigbee2MQTT's device list. A `devices.<key>.location` whose key matches
  no such device (not paired yet, removed, or known only as a placeholder) cannot be resolved
  to a lasting id and is not copied. Since the switch is one-way, the admin sees what would
  not be copied before confirming. The switch's own answer is authoritative, since the catalog
  can change between the preview and the switch.

## Considered Options

* Explicit one-way switch from the config to the database
* Layered: config as the base, database edits on top
* Database only, dropping `locations` and device locations from the config

## Decision Outcome

Chosen option: "Explicit one-way switch from the config to the database", the owner's design.
Layering needs a "deleted" marker for config entries, a rule for which source wins per field,
and leaves config edits that appear to do nothing. Database only breaks existing config files
and drops the config as a way to seed a new install.

### Consequences

* A `kv` row `locations.source` records the switch. Absent, locations come from the config, as
  today. `database`, they come from two new tables, `locations` and `device_locations`.
* A `Layout` in `app/src/zbui/layout.py` answers two questions: the locations in effect, in
  order, and a device's location. In config mode it answers from the config on every call,
  resolving the device through `Device.override` as today, so a rename or a placeholder
  replaced by the catalog behaves as it does now. In database mode it answers from an in-memory
  copy of the two tables, loaded at start and replaced after each committed write, never before
  the commit or after a failed one. `device_out`, `get_site`, the `GET /devices` filter,
  `AlertEngine.rules_for`, `_ancestors`, `_label` and `Notifier`'s muting read it instead of
  `cfg.locations` and `override().location`. The other `override()` fields (`label`, `hidden`,
  `stale_after`, `panels`) are read as today.
* Location writes, the switch included, take one `asyncio.Lock` and re-check the mode inside
  it, so two admins cannot create the same id, switch twice, or reorder against a list that
  changed meanwhile.
* Every change is written to the audit log and announced to signed-in clients as a `site` SSE
  event, so the dashboard regroups without a reload.
* Device assignments are keyed by IEEE address, so a rename (ADR-0016) no longer drops a
  device's location, as it does for a `devices.<friendly name>` entry today.

## Scope

### In scope

Acceptance criteria. Every new route below requires the admin role and, for writes, the CSRF
header; `GET /site` and `GET /devices` keep their viewer access. "Refused in config mode" means
409 with a detail naming the switch.

1. **Source.** `GET /site` gains `locations_source`: `"config"` or `"database"`. With no
   `locations.source` row, every reader behaves as today.
2. **Switch.** `POST /locations/import` copies the config's `locations` (id, name, parent, list
   order) into `locations`, and the effective location (as `Device.override` resolves it) of
   each device in Zigbee2MQTT's device list (`in_catalog`, hidden ones included) into
   `device_locations` keyed by device id, then writes `locations.source = database`, all in
   one transaction. It answers 200 with
   `{"locations": <count>, "devices": <count>, "unresolved": [<config keys>]}`, where
   `devices` counts the `device_locations` rows written (devices with a location) and
   `unresolved` lists the `devices.<key>` entries with a `location` that matched no such
   device. `GET /locations/import` answers the same body for what a switch would copy now,
   writing nothing. In database mode both answer 409. Names are trimmed as criterion 10 says
   before they are copied, and a config whose locations then breach criterion 10 in any way is
   refused by both with 422 naming the offending ids, and nothing is written.
   Audited as `location.import` with the three values.
3. **Ignored config.** In database mode, at start, when the YAML holds any `locations` or any
   `devices.<key>.location`, the app logs one warning giving the count of each and saying they
   no longer set locations, the `locations` ids serving only as the ids rules may name.
4. **Create.** `POST /locations` with `{"name", "parent"?}` creates a location at the end of
   the order and answers 201 with it. Its id is the name lowercased, each run of characters
   outside `a-z0-9` replaced by `-`, trimmed of `-`, cut to 59 characters (room for a `-200`
   suffix within the 63 characters ids allow) and trimmed of `-` again, `location` if that
   leaves nothing, and suffixed `-2`, `-3`, ... on collision. Ids never change afterwards.
   An unknown `parent` answers 422.
5. **Edit.** `PATCH /locations/{id}` with `name` and/or `parent` updates it: an absent field is
   left as it is, and `"parent": null` moves it to the top level. A body with neither answers
   422, as does a parent that is unknown, is the location itself or is one of its descendants.
6. **Order.** `PUT /locations/order` with `{"ids": [...]}` sets the order. A list that is not
   exactly the current ids, each once, answers 422.
7. **Delete.** `DELETE /locations/{id}` answers 204 and, in the same transaction, deletes the
   `device_locations` rows that named it, so those devices have no location. It answers 409
   while the location has children, or while a config rule's `match.location` names it, with
   the rule ids in the detail. An unknown id answers 404 here and on `PATCH`.
8. **Move a device.** `PUT /devices/{device_id}/location` with `{"location": <id or null>}`
   sets or clears the device's location and answers with the updated `DeviceOut`. A device id
   not in the registry, or hidden, answers 404, as every device route does. An unknown
   location id answers 422. A device not in Zigbee2MQTT's device list (a placeholder or a
   removed device) answers 409, as a rename does (ADR-0016), since a placeholder's id is
   replaced when the catalog arrives.
9. **Refused in config mode.** Criteria 4 to 8 are refused in config mode.
10. **Validation.** Names are trimmed as device names are (`trim` in `app/src/zbui/naming.py`),
    must be 1 to 60 characters, and must not contain a character `CONTROL` in that file
    matches; there may be at most 200 locations (the cap on `muted_locations`). Any breach
    answers 422.
11. **Startup references.** `SiteConfig._refs` is unchanged, so `./zbui check`, setup and app
    start refuse a YAML that is inconsistent with itself, in either mode. In database mode, a
    rule whose `match.location` names an id the `locations` table lacks is logged at start as an
    error naming the rule and saying locations are managed in zbui, and matches no device until
    a location with that id is created.
12. **Live effect.** After each change in criteria 2 and 4 to 8, without a restart: `GET /site`
    and `GET /devices` reflect it, alert rules match by the new tree, and a `site` SSE event is
    published. A firing or pending threshold alert whose rule no longer covers its device after
    the change returns to ok, and a firing one records a `resolved` event, as if its value had
    cleared. This runs inside the write lock, after the `Layout` is replaced. The web app reloads
    the site and device list on the `site` event, and the `GET /events` route description lists it.
13. **Push muting by id.** Alert events carry `location_id` beside `location`, and
    `muted_locations` is checked against the id, so a renamed location stays muted.
14. **Audit.** Criteria 4 to 8 are audited as `location.create`, `location.update`,
    `location.order`, `location.delete` and `device.location`, with the principal's email and
    the values written.
15. **UI: switch.** Settings shows admins a Locations section, which lists each location's name
    and id. In config mode the list is read-only, and the section offers "Manage locations in
    zbui", which explains that the switch is one-way and that `config/zbui.yaml` stops setting
    locations, shows what criterion 2's preview would copy and any unresolved keys, asks for
    confirmation, then switches.
16. **UI: manage.** In database mode the section adds, renames, re-parents, reorders (with move up
    and move down buttons) and deletes locations, and shows refusals from the API as errors; it no
    longer also says the YAML stops setting locations (owner, 2026-12-05). Each location shows its
    name, its id in square brackets and its parent on one line, and its controls on a line of their
    own below it (owner, 2026-12-06). In database mode the device page also gives admins a location
    select. Both meet WCAG 2.2 AA: every control has a visible label or accessible name, errors and
    results are announced, reordering needs no dragging, and focus stays on the moved row's button
    after a move. A Playwright test in `tests/e2e/test_e2e.py` switches, creates a location, moves
    it with the keyboard and checks focus and the announced status, and moves a device from its
    page. Since the switch is one-way and changes the shared stack, it runs after every test that
    needs locations from the config file (only the adoption test of
    [device-adoption.md](../specs/device-adoption.md) follows it) and moves the device back to its
    original location before it ends.
17. **Storage.** Alembic migration `0003` adds `locations` (`id` primary key, `name`, `parent`,
    `position`) and `device_locations` (`device_id` primary key, `location_id`), with no foreign
    keys: the app keeps them consistent inside its transactions. The storage tests for them run
    on SQLite, PostgreSQL and TimescaleDB: CI's `storage-postgres` job and the list in AGENTS.md
    ("Storage tests on PostgreSQL and TimescaleDB") name the new test file.
18. **No markup.** `test_web_renders_no_markup_from_strings` in `app/tests/test_rename.py` still
    passes over the new components.
19. **Docs.** `docs/architecture.md` section 4, the `locations` comment in
    `config/zbui.example.yaml`, the README's configuration table and `docs/hardware-day.md`'s
    note on names say the YAML seeds locations until the switch, and the architecture decision
    table lists this ADR as D15. `CHANGELOG.md` gets an *Added* line.
    `docs/api/openapi.json` is regenerated.

### Out of scope

* Switching back from the database to the config.
* Moving other device settings to the database: `label` (ADR-0016 renames in Zigbee2MQTT
  instead), `hidden`, `stale_after` and `panels` stay in the YAML. They later moved behind a
  switch of their own: [device-settings.md](../specs/device-settings.md).
* Alert rules in the database or the UI.
* Renaming the "Other devices" heading. It is the group for devices with no location; once
  every device has one, it is not shown.
* Moving several devices at once, and drag and drop.
* Stranded alerts from a config edit applied at restart, as today; only the changes in
  criteria 2 and 4 to 8 resolve them. Superseded by
  [alert-rescope-at-start.md](../specs/alert-rescope-at-start.md): a start now resolves them.
* A muting UI: `muted_locations` stays API-only, as today. Superseded by
  [user-prefs.md](../specs/user-prefs.md): Settings sets mutes, and a muted location covers the
  locations inside it.

### Deferred

None yet.

### Assumptions

* The switch is an admin action in the UI rather than a config key, so the YAML that seeded the
  database never has to change, and the admin chooses when: after the devices the config names
  have joined, which the preview shows.
* Admin, not operator: locations change what every user sees and which alerts fire.
* Ids are derived from the name and never change, so config rules and user preferences that name
  them keep working through a rename.
* Deleting a location that holds devices is allowed and unassigns them, rather than refused: the
  devices stay visible under "Other devices", and moving them back is one select each.
* A deleted location's id left in a user's `muted_locations` matches nothing and is not cleaned
  up; it mutes again only if a location with that id is created later.
* The dashboard keeps grouping by a device's own location, not by top-level ancestor; the tree
  matters only for alert rules, as today.
* `site` is a new SSE event rather than a reuse of `catalog`, so clients that only need the
  device list are not made to reload the site.
* One app process: the image runs a single `serve` with no workers, so one in-memory `Layout`
  and one lock are enough. A second replica would need both moved into the database.
* A removed device's `device_locations` row is kept, so a device re-paired under the same IEEE
  address returns to its location.
* Location names need not be unique, as in the config today.
* A stranded alert returns to ok with a `resolved` event rather than being deleted, so the
  alert history and push followers see it end. Its push is labeled and muted by the device's
  new location, so a user who muted only one of the two locations gets one of the pair.
* Every location change re-checks all pending and firing config-rule alerts, not only those of
  the devices it moved. A device hidden in the YAML after its alert fired has no rules, so the
  next location change resolves that alert too.

## Threat model

What crosses the boundary, and who controls it:

* API requests to the new routes, from users signed in through Pomerium.
* Location names typed by an admin, shown to every user and carried in push notifications.

What must be refused, each with its own test:

1. A viewer or operator calling any new route: 403 (the criteria lead-in).
2. A write without the CSRF header: 403, via the existing middleware (the criteria lead-in).
3. A name empty after trimming, over 60 characters or holding a control character, a 201st
   location, an unknown or cyclic parent, and an order list that is not a permutation: 422,
   and nothing written (criteria 4 to 6 and 10).
4. A device id not in the registry or hidden: 404 (criterion 8).
5. A location name rendered as markup: `web/src` uses no `{@html` and no `innerHTML`, asserted on
   source because the property is textual (criterion 18).

CI already runs secret scanning (gitleaks), an npm audit and a Python dependency audit
(`pip-audit`).
