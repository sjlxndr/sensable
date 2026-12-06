# Spec: per-device settings managed from the zbui UI

Status: implemented (PR #72). Phase 1 of
[ADR-0018](../adr/0018-manage-site-config-from-the-zbui-ui.md).

Superseded in part by [location-panels.md](location-panels.md): this switch still governs
panels, but they are copied from the top-level `panels:` list into the `panels` table, edited on
each location's page through `/api/v1/panels`, and the `device_settings.panels` column is gone.
The switch report's `unresolved_compare` is now `unresolved_optional`.

Superseded in part by [chart-panel.md](chart-panel.md): a device setting may also be a
`designation` (`PATCH /devices/{id}/settings`, the `device_settings.designation` column), which
the switch copies with `hidden` and `stale_after`. Cycles panels are replaced by chart panels.

Superseded in part by [card-properties.md](card-properties.md): a device setting may also be
`card_properties`, the readings its card shows (the `device_settings.card_properties` column),
which has no key in the file, so the switch copies null.

Superseded in part by [device-labels.md](device-labels.md) and
[ADR-0024](../adr/0024-device-labels-in-zbui.md): `label` is now a device setting too. The switch
copies it, an install already switched copies it once at start, and from then on the file's labels
are ignored. Where this spec says `label` is read as today, keeps working from the file after the
switch, or is ADR-0016's (Behavior, "Source"; Out of scope; Assumptions), and where `name_refs`
lists an entry for its `label` (criterion 15), that holds only before the switch.

## Audience

Whoever implements phase 1, who works from the acceptance criteria, and the owner, who uses
the result to set up a cycles panel on the greenhouse plug without editing
`config/zbui.yaml`. Operators land here to learn which `devices` keys stop taking effect after
the switch.

## Problem

Three per-device settings live only in `config/zbui.yaml`, under `devices.<key>`: `panels`,
`hidden` and `stale_after` (`DeviceOverride` in `app/src/zbui/config.py`). Changing one means
editing the file and running `./zbui up`, and nothing checks that a panel's property is one
the device reports, so a typo yields a panel that never shows a cycle.

Where they are read today, through `Device.override` in `app/src/zbui/registry.py` unless
noted:

* `hidden`: `Registry.visible`; `get_device` and `compare_device` in
  `app/src/zbui/api/routes.py`; `AlertEngine.rules_for`, `on_availability` and `tick` in
  `app/src/zbui/alerts.py`.
* `stale_after`: `AlertEngine.tick`.
* `panels`: `device_out` and `panel_of` in `app/src/zbui/api/routes.py`; `name_refs` in
  `app/src/zbui/naming.py`, which reads `cfg.devices` directly (criterion 15).

## Behavior

The shape is ADR-0017's: a one-way switch per area, after which zbui's database sets the area
and the file's entries for it stop taking effect.

### Source

A `kv` row `device_settings.source` records the switch. Absent, the three settings come from
the config, as today. `database`, they come from a new table, `device_settings`, keyed by the
device's IEEE address.

A `DeviceSettings` reader in `app/src/zbui/device_settings.py` answers one question: a device's
`hidden`, `stale_after` and `panels`. In config mode it answers from `Device.override` on every
call. In database mode it answers from an in-memory copy of the table, loaded at start and
replaced after each committed write, never before the commit or after a failed one; a device
with no row has the defaults (not hidden, no stale-after, no panels). Every reader listed under
Problem except `name_refs` uses it for these three fields. `label` and `location` are read as
today: `label` is ADR-0016's, and `location` is ADR-0017's `Layout`.

### What the API shows

`DeviceOut` gains `stale_after`: the device's own stale-after in the duration form (`30m`), or
null when it uses the site default. `SiteOut` gains `stale_after_default`: the duration form of
`alerts.defaults.stale_after`, or null when the site has no default, in which case only
devices with their own stale-after raise stale alerts. `DeviceOut` does not gain `hidden`,
since a hidden device is not in `GET /devices`.

### Switch

`GET /device-settings/import` previews and `POST /device-settings/import` performs the switch.
The switch works on the devices in Zigbee2MQTT's device list (`Device.in_catalog`).
Placeholder devices are not resolved, since their ids are not stable, and neither are removed
ones, which are not in the list: an entry for either is reported as `unresolved` and not copied,
so it does not come back if the device rejoins.

An entry **holds a setting** when it has a non-default value: `panels` not empty, `hidden:
true`, or `stale_after` set. For each device in the list, the switch takes the entry
`Device.override` picks (the friendly-name key before the IEEE key) and copies the settings it
holds, keyed by IEEE address. A panel's `compare.device` is resolved to an IEEE address among
the devices in the list, the same way.

Both answer:

```json
{"devices": 2, "panels": 1,
 "unresolved": ["devices.old_plug"],
 "unresolved_compare": ["devices.greenhouse_plug.panels.heater.compare.device"],
 "invalid": []}
```

* `devices`: devices with at least one setting copied. `panels`: panels copied.
* `unresolved`: `devices.<key>` entries that hold a setting and are not copied, because the key
  matches no device in the list, or because it is the IEEE key of a device whose friendly-name
  key `Device.override` picks instead.
* `unresolved_compare`: panels whose compare device matches no device in the list, or is
  hidden in the config. The panel is copied without its compare series, which `compare_device`
  answers as null today in both cases.
* `invalid`: config paths whose value the edit routes would refuse (criteria 6 and 12, apart
  from a hidden compare device, which goes in `unresolved_compare`), with the reason, for
  example `devices.greenhouse_plug.designation.property: 'pwer' is not a numeric or binary
  property of the device`. The preview lists them; `POST` answers 422 with the same body and
  writes nothing while the list is not empty. The operator fixes the YAML, runs `./zbui up`,
  and switches. So the database never holds a setting the edit routes would refuse.

### Edits

In database mode an admin can, for a device in the device list:

* hide or unhide it, and set or clear its stale-after;
* add a panel, change one, remove one, and set their order.

A new panel's id is a slug of its title, unique within the device, or `panel` when nothing is
left of the title; changing the title keeps the id, so the panel's API paths do not move. The
only kind is `cycles`. A panel's compare device is given and stored as the device's IEEE
address (`DeviceOut.id`), so a rename does not break it.

### Effect

After each committed change, without a restart:

* `GET /devices`, `GET /devices/{id}` and the panel endpoints answer from the new settings.
  Cycles are computed from stored readings when asked (docs/specs/heater-cycles.md), so a
  changed `property` or `above` applies to past data too.
* Hiding a device returns each of its pending or firing alerts to ok, with the usual resolved
  event and push. Config-rule alerts already do, through `AlertEngine.rescope`, because
  `rules_for` answers no rules for a hidden device. `rescope` skips built-in alerts (offline,
  stale, battery) today, so it is extended to return those of a hidden device to ok as well,
  through the same `_transition`.
* Unhiding a device starts evaluating it again: threshold and battery alerts on its next
  reading, stale on the next `tick`, and offline at once when its last availability is offline
  ([alerts-per-device.md](alerts-per-device.md), Behavior 7), or else on its next availability
  message.
* A changed stale-after is used by the next `tick` to raise a stale alert. A stale alert that
  is already firing clears, as today, on the device's next reading.
* Signed-in clients get a `site` SSE event, which already reloads the site, the devices and the
  alerts (`reloadSite` in `web/src/lib/state.svelte.ts`).

### Hidden devices

A hidden device stays out of `GET /devices`, and every device route answers 404 for it, as
today, with one exception: `PATCH /devices/{id}/settings`, so that an admin can unhide it.
Admins see the hidden devices in Settings and unhide them from there, because a hidden device
has no page to do it from.

A panel whose compare device is later hidden answers `compare: null`, as today
(`compare_device`), and the Edit form shows None for it. Saving that panel from the form removes
the compare series.

### Removed devices

Rows are keyed by IEEE address and are kept when a device leaves the device list, so a device
that rejoins with the same address gets its settings back. A replacement device has a new
address and starts with none. The edit routes answer 409 for a device outside the list, so a
removed device's row stays until the device returns.

## Scope

### In scope

Acceptance criteria. "Refused in config mode" means 409 with a detail naming the switch.

1. **Source.** `GET /site` gains `device_settings_source`: `"config"` or `"database"`. With no
   `device_settings.source` row, every reader behaves as today.
2. **Shown settings.** `DeviceOut.stale_after` and `SiteOut.stale_after_default` answer as
   described above, in both modes.
3. **Preview.** `GET /device-settings/import` answers the body above and writes nothing. 409 in
   database mode.
4. **Switch.** `POST /device-settings/import` copies the settings, records `database` and
   answers the same body, in one transaction. 422 with the body, writing nothing, while
   `invalid` is not empty. 409 in database mode.
5. **Ignored config.** In database mode, at start, when the YAML holds any `panels`, `hidden:
   true` or `stale_after` under `devices`, the app logs one warning giving the count of each and
   saying they no longer take effect.
6. **Settings.** `PATCH /devices/{id}/settings` with `hidden` and/or `stale_after` answers
   `{"hidden", "stale_after"}`. An absent field is left as is; `stale_after: null` clears it, so
   the device uses `alerts.defaults.stale_after`. An empty body is 422 ("nothing to change"),
   and so is `hidden: null`. `stale_after` is a string in the form `parse_duration` in
   `app/src/zbui/config.py` accepts (`30m`, `2h`, `1.5h`, `1d`) or a JSON number of seconds,
   and must be a whole number of seconds from 1 minute to 365 days. It works on a hidden
   device. Refused in config mode.
7. **Hidden list.** `GET /device-settings/hidden` lists the hidden devices in the device list,
   with id and label, in either mode.
8. **Add a panel.** `POST /devices/{id}/panels` with `{"kind": "cycles", "title", "property",
   "above"?, "compare"?: {"device_id", "property"}}` adds it at the end and answers 201 with the
   panel as `device_out` shows it. An omitted `above` is 0, as in `CyclesPanel`; an omitted
   `compare` means none. Refused in config mode.
9. **Change a panel.** `PUT /devices/{id}/panels/{panel_id}` replaces the panel's settings with
   the same body, so an omitted `compare` removes it; the id is kept. 404 for an unknown panel.
   Refused in config mode.
10. **Remove a panel.** `DELETE /devices/{id}/panels/{panel_id}` answers 204. 404 for an unknown
    panel. Refused in config mode.
11. **Order.** `PUT /devices/{id}/panel-order` with `{"ids": [...]}` sets the order. A list
    that is not every panel id exactly once is 422. Refused in config mode.
12. **Panel validation.** Each refusal is 422 with a detail naming the field:
    * `title` is trimmed as device names are (`trim` in `app/src/zbui/naming.py`) and must be 1
      to 60 characters with no control characters.
    * `property` must be a numeric or binary property in the device's `properties`.
    * `above` must be a finite number.
    * `compare.device_id` must be the IEEE address of a device in the device list that is not
      hidden, and `compare.property` a numeric property in its `properties`.
    * A device holds at most 20 panels.
13. **Refusals.** Each has a test:
    * a viewer or operator on any new route: 403;
    * a write without the CSRF header: 403;
    * an unknown device: 404; a hidden device on any route but criterion 6: 404;
    * a device outside the device list on criteria 6 and 8 to 11: 409, as `Locations.move`
      answers;
    * a write in config mode: 409; `POST /device-settings/import` in database mode: 409;
    * criterion 6's empty body, `hidden: null` and out-of-range `stale_after`: 422;
    * criterion 12's panel rules: 422;
    * an unknown field in any new request body: 422, since the new input models set
      `extra="forbid"`.
14. **Live effect.** After each change in criteria 4, 6 and 8 to 11: the readers answer from it
    without a restart, hiding returns the device's alerts to ok (built-in ones included), and a
    `site` SSE event is published. The `GET /events` description says `site` also follows
    device settings changes.
15. **Rename.** `name_refs` gains two arguments, the `DeviceSettings` reader and ADR-0017's
    `Layout`, for their two sources. While device settings come from the database it lists no
    `devices.<key>.panels.*.compare.device` path, since the database refers to compare devices
    by IEEE address, and lists `devices.<name>` only when that entry holds a `label`, or a
    `location` while `Layout` answers from the config. Its one caller, `get_device_name` in
    `app/src/zbui/api/routes.py`, passes both. A test renames a device used as a compare
    device after the switch and shows the panel still compares against it.
16. **Audit.** Criteria 4, 6 and 8 to 11 are audited as `device_settings.import` (no target,
    the answer body as detail), `device.settings`, `device.panel.create`,
    `device.panel.update`, `device.panel.delete` and `device.panel.order` (the device id as
    target, the written fields as detail).
17. **Concurrency.** Every write, the switch included, takes one `asyncio.Lock` and re-checks
    the mode inside it.
18. **Storage.** Alembic migration `0004` adds `device_settings` (`device_id` primary key,
    `hidden` not null, `stale_after_seconds` nullable integer, `panels` JSON not null). It
    runs on SQLite, PostgreSQL and TimescaleDB. The new test file joins the fixed list that CI's
    `storage-postgres` legs run (`.github/workflows/ci.yml`), and the list and command in
    `AGENTS.md`.
19. **UI: switch.** Settings shows admins a Device settings section. In config mode it explains
    that the switch is one-way and that `config/zbui.yaml` stops setting panels, hidden and
    stale-after, shows criterion 3's preview with any unresolved and invalid entries, asks for
    confirmation, then switches; while `invalid` is not empty it says what to fix and does not
    offer the switch. In database mode it lists the hidden devices, each with an "Unhide <label>"
    button; it no longer also says the YAML stops setting them (owner, 2026-12-05).
20. **UI: device page.** In database mode, an admin on a device in the device list sees, in the
    Device section:
    * a Hide device button, with a confirmation, after which the app goes to the dashboard and
      announces that the device is hidden;
    * a Stale after field, blank meaning the site default, which its hint shows
      (`stale_after_default`, or "none" when it is null);
    * the device's panels in order, each with "Edit <title>", "Remove <title>" (with a
      confirmation), "Move <title> up" and "Move <title> down" buttons;
    * a panel form, for Add and Edit: Title; Property, a list of the device's numeric and binary
      properties with their units; On above, with the property's unit; Compare with, None or one
      of the other visible devices; and Compare property, a list of that device's numeric
      properties.
21. **UI: accessibility.** Criteria 19 and 20 meet WCAG 2.2 AA, as CONTRIBUTING.md asks: every
    control has a visible label or an accessible name naming what it acts on; refusals from the
    API are shown next to the control in a `role="alert"` element, and results are announced in
    a `role="status"` element; confirmations are a modal `<dialog>`, as the Locations switch
    is, with Cancel focused when it opens and focus back on the opener when it closes without
    acting; reordering needs no dragging, and focus stays on the moved panel's button after a
    move; after a remove, focus goes to the panel list's heading, and after a save, to the
    saved panel's Edit button; targets are at least 44 px; both color schemes are readable.
22. **No markup.** A panel title holding markup is stored and answered verbatim (a test), and
    `test_web_renders_no_markup_from_strings` in `app/tests/test_rename.py` still passes, so
    the web app has no `{@html}` or `innerHTML` that could render it as markup.
23. **e2e.** A Playwright test in `tests/e2e/test_e2e.py`, as an admin:
    * opens Settings, sees the preview, and switches device settings;
    * sees the example config's Heater panel on `greenhouse_plug` still shown, as copied;
    * adds a second cycles panel there with property `power`, sees its section, moves it up
      with the keyboard and checks focus and the announced status, then removes it;
    * submits an empty title and sees the API's refusal next to the field;
    * hides `greenhouse_plug`, sees it gone from the dashboard, unhides it from Settings, and
      sees it back.

    The switch is one-way, so the test runs after every test that reads device settings from
    the config, and before `test_manage_locations_last` (which only the adoption test of
    [device-adoption.md](device-adoption.md) follows). It leaves the plug visible with only its
    Heater panel.
24. **Docs.** `config/zbui.example.yaml`'s `panels`, `hidden` and `stale_after` comments,
    `docs/architecture.md` and `CHANGELOG.md` say the switch exists and what it stops.
    `docs/api/openapi.json` is regenerated (`make openapi`). A note in each of
    `docs/specs/panels.md` (panel editing out of scope; settings from the site config, in its
    Threat model), `docs/specs/heater-cycles.md` (compare device by friendly name or IEEE
    address) and `docs/adr/0017-manage-locations-from-the-zbui-ui.md` (`hidden`, `stale_after`
    and `panels` stay in the YAML) points here.

### Out of scope

* Labels, renamed through Zigbee2MQTT (ADR-0016), and locations (ADR-0017).
* Alerts, units, retention and features: ADR-0018 phases 2 to 4.
* A second panel kind (#18).
* Switching back from the database to the file.
* Editing these settings in config mode.
* Deleting the stored settings of a device that has left the device list.

### Deferred

* A hidden battery device raised battery-low alerts
  ([#73](https://github.com/sjlxndr/zbui/issues/73)); fixed by
  [alert-rescope-at-start.md](alert-rescope-at-start.md), which also returns the open alerts of
  a device hidden in the config to ok at startup.

### Assumptions

* The table holds all three settings as one row per device, with `panels` as JSON, rather than
  a table per setting: they are always read together, and the row is small.
* The switch refuses while the config holds a setting the edit routes would refuse, as
  ADR-0017's switch does for location names, so the database holds only valid settings.
* A compare device that cannot be resolved at the switch, or is hidden in the config, drops
  the compare series rather than the panel, and the preview names it, so the switch copies as
  much as it can.
* `stale_after` gets bounds (1 minute to 365 days) that the config does not have, so a typo in
  the UI cannot set seconds or centuries, and must be whole seconds, which the duration form
  answers exactly. A config value that breaks either is listed in `invalid`.
* `label` keeps working from the file after the switch: it is not one of phase 1's settings,
  and ADR-0016 rejected database labels.
* A new panel's id derives from its title, as a location's does from its name (`new_id` in
  `app/src/zbui/layout.py`), with `panel` as the fallback.
* Panel order has its own path, `/devices/{id}/panel-order`, so that no panel id can collide
  with it.
* A changed stale-after does not clear a stale alert that is already firing; the next reading
  does, as after a config change today.
* Saving a panel whose compare device is hidden removes the compare, rather than keeping a
  reference the form cannot show.
* The in-memory copy is the only one, because the app runs as one process (`uvicorn.run` in
  `app/src/zbui/__main__.py` sets no workers). A second worker or replica would need the copy
  reloaded on change.
* The real greenhouse plug reports `power` as numeric, as the simulator's model does
  (`simulator/src/zbsim/models.json`). To be checked on hardware day; the preview's `invalid`
  list shows it otherwise.

## Threat model

* **What crosses:** request bodies from signed-in admin sessions: panel titles, property names,
  thresholds, compare references, the hidden flag and durations. Admins are people other than
  the owner, so these are untrusted input. The switch also copies the config, which the owner
  controls, and validates it the same way.
* **Who controls it:** any user with the admin role, or anyone holding an admin's session.
* **What must be refused:** criterion 13, each with a test. A title holding markup is not
  refused but kept as text (criterion 22).
* **CI scanning:** CI runs `pip-audit` and `npm audit` on the dependencies and gitleaks for
  secrets (`.github/workflows/ci.yml`), so no scanning finding is filed.
