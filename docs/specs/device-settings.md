# Spec: per-device settings managed from the zbui UI

Status: spec, in review. Feature branch `feature/device-settings`. Phase 1 of
[ADR-0018](../adr/0018-manage-site-config-from-the-zbui-ui.md).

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
  `app/src/zbui/naming.py`, which reads `cfg.devices` directly (criterion 13).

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
replaced after each committed write, never before the commit or after a failed one. Every
reader listed under Problem except `name_refs` uses it for these three fields.
`label` and `location` are read as today: `label` is ADR-0016's, and `location` is ADR-0017's
`Layout`.

### Switch

`GET /device-settings/import` previews and `POST /device-settings/import` performs the switch.
For every device in Zigbee2MQTT's device list, the switch resolves the device's override the way
`Device.override` does and copies its three settings, keyed by IEEE address. A panel's
`compare.device` is resolved to that device's IEEE address the same way. Both answer:

```json
{"devices": 2, "panels": 1, "unresolved": ["devices.old_plug"],
 "unresolved_compare": ["devices.greenhouse_plug.panels.heater.compare.device"]}
```

* `devices`: devices with at least one setting copied. `panels`: panels copied.
* `unresolved`: `devices.<key>` entries holding any of the three settings whose key matches no
  device in the list. They are not copied.
* `unresolved_compare`: panels whose compare device matches no device in the list. The panel is
  copied without its compare series.

### Edits

In database mode an admin can, for a device in Zigbee2MQTT's device list:

* hide or unhide it, and set or clear its stale-after;
* add a panel, change one, remove one, and set their order.

A new panel's id is a slug of its title, unique within the device, or `panel` when nothing
is left of the title; changing the title keeps the id, so the panel's API paths do not move.
The only kind is `cycles`.

### Effect

After each committed change, without a restart:

* `GET /devices`, `GET /devices/{id}` and the panel endpoints answer from the new settings.
* Hiding a device returns each of its pending or firing alerts to ok. Config-rule alerts
  already do, through `AlertEngine.rescope`, because `rules_for` answers no rules for a hidden
  device. `rescope` skips built-in alerts (offline, stale, battery) today, so it is extended to
  return those of a hidden device to ok as well, through the same `_transition`.
* A new stale-after applies from the next `tick`.
* Signed-in clients get a `site` SSE event, which already reloads the site, the devices and the
  alerts (`reloadSite` in `web/src/lib/state.svelte.ts`).

### Hidden devices

A hidden device stays out of `GET /devices` and answers 404 on `GET /devices/{id}`, as today.
Admins see the hidden devices in Settings and unhide them from there, because a hidden device
has no page to do it from.

## Scope

### In scope

Acceptance criteria. Every new route requires the admin role and, for writes, the CSRF header.
"Refused in config mode" means 409 with a detail naming the switch. "In the device list" means
`Device.in_catalog`; a device outside it answers 409, as `Locations.move` does.

1. **Source.** `GET /site` gains `device_settings_source`: `"config"` or `"database"`. With no
   `device_settings.source` row, every reader behaves as today.
2. **Preview.** `GET /device-settings/import` answers the body above and writes nothing. 409 in
   database mode.
3. **Switch.** `POST /device-settings/import` copies the settings, records `database` and
   answers the same body, in one transaction. 409 in database mode.
4. **Ignored config.** In database mode, at start, when the YAML holds any `panels`, `hidden`
   or `stale_after` under `devices`, the app logs one warning giving the count of each and
   saying they no longer take effect.
5. **Settings.** `PATCH /devices/{id}/settings` with `hidden` and/or `stale_after` answers
   `{"hidden", "stale_after"}`, with `stale_after` in the duration form or null. An absent
   field is left as is; `stale_after: null` clears it, so the device uses
   `alerts.defaults.stale_after`. `stale_after` takes the config's duration form (`30m`, `2h`,
   `1d`) and must be from 1 minute to 365 days. It works on a hidden device, so that it can be
   unhidden. Refused in config mode.
6. **Hidden list.** `GET /device-settings/hidden` lists the hidden devices in the device list,
   with id and label, in either mode.
7. **Add a panel.** `POST /devices/{id}/panels` with `{"kind": "cycles", "title", "property",
   "above"?, "compare"?: {"device_id", "property"}}` adds it at the end and answers 201 with the
   panel as `device_out` shows it. Refused in config mode.
8. **Change a panel.** `PUT /devices/{id}/panels/{panel_id}` replaces the panel's settings with
   the same body; the id is kept. 404 for an unknown panel. Refused in config mode.
9. **Remove a panel.** `DELETE /devices/{id}/panels/{panel_id}` answers 204. 404 for an unknown
   panel. Refused in config mode.
10. **Order.** `PUT /devices/{id}/panel-order` with `{"ids": [...]}` sets the order. A list
    that is not every panel id exactly once is 422. Refused in config mode.
11. **Panel validation.** Each refusal is 422 with a detail naming the field:
    * `title` is trimmed as device names are (`trim` in `app/src/zbui/naming.py`) and must be 1
      to 60 characters with no control characters.
    * `property` must be a numeric or binary property in the device's `properties`.
    * `above` must be a finite number.
    * `compare.device_id` must be a device in the device list that is not hidden, and
      `compare.property` a numeric property in its `properties`.
    * A device holds at most 20 panels.
    * Unknown fields are refused: the new input models set `extra="forbid"`.
12. **Live effect.** After each change in criteria 3 and 5 to 10: the readers answer from it
    without a restart, hiding returns the device's alerts to ok, and a `site` SSE event is
    published. The `GET /events` description says `site` also follows device settings changes.
13. **Rename.** `name_refs` lists no `panels.*.compare.device` path in database mode, because
    the database refers to compare devices by IEEE address.
14. **Audit.** Criteria 3 and 5 to 10 are audited as `device_settings.import`,
    `device.settings`, `device.panel.create`, `device.panel.update`, `device.panel.delete` and
    `device.panel.order`, with the device id as target and the written fields as detail.
15. **Concurrency.** Every write, the switch included, takes one `asyncio.Lock` and re-checks
    the mode inside it.
16. **Storage.** Alembic migration `0004` adds `device_settings` (`device_id` primary key,
    `hidden` not null, `stale_after_seconds` nullable integer, `panels` JSON not null). It runs
    on SQLite, PostgreSQL and TimescaleDB. The new test file joins the fixed list that CI's
    `storage-postgres` legs run (`.github/workflows/ci.yml`), and the list and command in
    `AGENTS.md`.
17. **UI: switch.** Settings shows admins a Device settings section. In config mode it explains
    what the switch does, shows the preview, including any unresolved entries, and switches
    after a confirmation. In database mode it says the YAML no longer sets these three
    settings and lists the hidden devices, each with an Unhide button.
18. **UI: device page.** In database mode, an admin on a device in the device list sees, in the
    Device section:
    * a Hide device button, with a confirmation, which returns to the dashboard;
    * a Stale after field, blank meaning the site default, which it shows;
    * the device's panels, each with Edit, Remove (with a confirmation), Move up and Move down;
    * an Add panel form: Title; Property, a list of the device's numeric and binary properties
      with their units; On above, with the property's unit; Compare with, a list of the other
      visible devices or None; and Compare property, a list of that device's numeric properties.
    Errors from the API are shown next to the control that caused them, in a `role="alert"`
    element, and focus returns to the control after each change.
19. **No markup.** A panel title holding markup is stored and answered verbatim (a test), and
    `test_web_renders_no_markup_from_strings` in `app/tests/test_rename.py` still passes, so
    the web app has no `{@html}` or `innerHTML` that could render it as markup.
20. **e2e.** `tests/e2e/test_e2e.py` signs in as an admin, switches device settings, sees the
    example config's Heater panel on `greenhouse_plug` still shown (copied by the switch), adds
    a second cycles panel there with property `power`, and sees its section on the device
    page. The switch is one-way, so the test runs after every test that reads device settings
    from the config, and before `test_manage_locations_last`, which stays last.
21. **Docs.** `config/zbui.example.yaml`'s `panels`, `hidden` and `stale_after` comments,
    `docs/architecture.md` and `CHANGELOG.md` say the switch exists and what it stops.
    `docs/api/openapi.json` is regenerated (`make openapi`).

### Out of scope

* Labels, renamed through Zigbee2MQTT (ADR-0016), and locations (ADR-0017).
* Alerts, units, retention and features: ADR-0018 phases 2 to 4.
* A second panel kind (#18).
* Switching back from the database to the file.
* Editing these settings in config mode.

### Deferred

* A hidden battery device still raises battery-low alerts, because `AlertEngine.on_values`
  adds the built-in rule without checking `hidden`
  ([#73](https://github.com/sjlxndr/zbui/issues/73)). Until it is fixed, a battery-low alert
  that hiding returned to ok fires again on the device's next reading. The same is true of a
  device hidden in the config today.

### Assumptions

* The table holds all three settings as one row per device, with `panels` as JSON, rather than
  a table per setting: they are always read together, and the row is small.
* A compare device that cannot be resolved at the switch drops the compare series rather than
  the panel, and the preview names it, so the switch copies as much as it can.
* `stale_after` gets bounds (1 minute to 365 days) that the config does not have, so a typo in
  the UI cannot set seconds or centuries.
* `label` keeps working from the file after the switch: it is not one of phase 1's settings,
  and ADR-0016 rejected database labels.
* A new panel's id derives from its title, as a location's does from its name (`new_id` in
  `app/src/zbui/layout.py`), with `panel` as the fallback.
* Panel order has its own path, `/devices/{id}/panel-order`, so that no panel id can collide
  with it.

## Threat model

* **What crosses:** request bodies from signed-in admin sessions: panel titles, property names,
  thresholds, compare references, the hidden flag and durations. Admins are people other than
  the owner, so these are untrusted input.
* **Who controls it:** any user with the admin role, or anyone holding an admin's session.
* **What must be refused**, each with a test (criteria 5, 10 and 11, plus):
  * a viewer or operator calling any new route: 403;
  * a write without the CSRF header: 403;
  * a device not in the device list: 409; an unknown device: 404;
  * a title holding markup is not refused but kept as text (criterion 19).
* **CI scanning:** CI runs `pip-audit` and `npm audit` on the dependencies and gitleaks for
  secrets (`.github/workflows/ci.yml`), so no scanning finding is filed.
