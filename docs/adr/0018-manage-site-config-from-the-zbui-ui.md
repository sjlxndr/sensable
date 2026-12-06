---
status: proposed
date: 2026-11-29
---

# Manage the site config from the zbui UI

Amended by [ADR-0024](0024-device-labels-in-zbui.md): `label` moves with the device-settings
switch, not with ADR-0016.

Superseded in part by [docs/plans/configurability.md](../plans/configurability.md): `site`
moves to the UI behind its own switch, because setup does not use it after all (D3), and
`features` move to the UI in phase 4 (D5), which settles the open decision below. Phase 4
runs before phase 2 and takes `metrics_enabled` from `.env` with it (D8,
[docs/specs/features-switch.md](../specs/features-switch.md)).

## Audience

The owner, who settles the open decisions below, and whoever writes each phase's spec, who
takes the goal, the phase order and the conflicts from here. Operators editing
`config/zbui.yaml` land here to learn which sections stop taking effect once the UI manages
them.

## Context and Problem Statement

The requirement as stated by the owner: manage the site config from the zbui UI. The goal
covers everything in `config/zbui.yaml` except `auth` and `site`. Setup
(`app/src/zbui/setup.py`) reads those two before the app starts, so they stay in the file, as
does `version`, the file's own format number.

Two areas already moved: device names ([ADR-0016](0016-rename-devices-from-the-zbui-ui.md),
renamed in Zigbee2MQTT) and locations ([ADR-0017](0017-manage-locations-from-the-zbui-ui.md),
a one-way switch from the file to zbui's database). What is left:

* **Per device** (`DeviceOverride` in `app/src/zbui/config.py`): `hidden`, `stale_after`.
  `label` is covered by ADR-0016 and `location` by ADR-0017.
* **Panels:** the top-level `panels` list
  ([docs/specs/location-panels.md](../specs/location-panels.md)).
* **Alerts:** `alerts.defaults`, `alerts.rules`, `alerts.max_notifications_per_hour`.
* **Site-wide settings:** `units`, `retention`, `features`.

The app reads each of these from the file at start, and several readers build state from it
once, in `__init__` (`AlertEngine` builds its rules there).

## Phases

Each phase gets its own spec, branch and PR, in this order:

1. **Per-device settings:** panels, hidden, stale-after. This is what the owner needs first,
   to set up a cycles panel on the greenhouse plug. The panel form offers only properties the
   device reports. Panels have since moved off devices onto locations, under the same switch
   ([docs/specs/location-panels.md](../specs/location-panels.md)), and the cycles panel became
   a designation on the plug and a chart panel
   ([docs/specs/chart-panel.md](../specs/chart-panel.md)), both under this switch.
2. **Alerts:** defaults, rules and the notification cap.
3. **Units and retention.**
4. **Features:** `control` and `pairing`.

## Where these conflict

* **ADR-0017's switch was for one area.** A one-way switch per area leaves an install with
  some areas in the file and some in the database, and the admin has to track which. A single
  switch would move areas whose UI is not built yet. Settled under Decided.
* **Alert rules name locations, and `./zbui check` validates those names from the file.**
  ADR-0017 kept the rules' location references in the file for this reason: `SiteConfig._refs`
  refuses an unknown location at setup, before the app starts. Rules in the database lose that
  check, and a rule naming a deleted location needs a defined behavior instead. Rules also name
  devices (`match.device`), which `_refs` does not check.
* **`features` are safety opt-ins.** [ADR-0010](0010-device-control-feature-flag.md) keeps
  control off by default because it "increases the impact of a bug or stolen session". In the
  file, turning it on takes shell access to the host. In the UI it takes an admin session, which
  is the thing ADR-0010 guards against.
* **Shortening `retention` deletes data.** The next prune removes readings older than the new
  limit, and that cannot be undone. A file edit has the same effect, but a UI field makes it one
  click.
* **The file is the record of the config.** An operator can diff it, keep it in their own
  version control and copy it to a new install. Settings in the database are only in the
  database and its backups.

## Decided

* **One switch per area**, as for locations (ADR-0017). Each phase adds its own one-way switch
  from the file to zbui's database, and ships without waiting for the later phases. Until all
  four land, an install can run some areas from the file and some from the database, so the
  Settings page shows which source each area uses.
* **The file seeds an area until its switch, then stops setting it**, as for locations. After
  the switch the database wins: the file's entries for that area stop taking effect, the app
  logs a warning at start while the file still holds them. The UI shows an area's controls once
  it is switched, and does not also say the file stops setting it (owner, 2026-12-05).
* **Phase 1's storage and validation** are in
  [docs/specs/device-settings.md](../specs/device-settings.md): one `device_settings` row per
  device, and API validation that checks a panel's property against what the device reports.

## Open decisions

Settled in the spec of the phase that first needs them:

* What happens to a database alert rule whose device or location is removed (phase 2).
  Answered by [docs/specs/alerts-switch.md](../specs/alerts-switch.md), Behavior 12: deleting a
  location a rule names is refused, and a rule whose device is gone stays, matches nothing and
  is listed with "device not found".
* Whether `features` move to the UI at all, or stay in the file as the one opt-in that needs
  host access (phase 4).
