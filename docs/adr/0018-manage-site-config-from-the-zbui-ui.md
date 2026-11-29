---
status: proposed
date: 2026-11-29
---

# Manage the site config from the zbui UI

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

* **Per device** (`DeviceOverride` in `app/src/zbui/config.py`): `panels`, `hidden`,
  `stale_after`. `label` is covered by ADR-0016 and `location` by ADR-0017.
* **Alerts:** `alerts.defaults`, `alerts.rules`, `alerts.max_notifications_per_hour`.
* **Site-wide settings:** `units`, `retention`, `features`.

The app reads each of these from the file at start, and several readers build state from it
once, in `__init__` (`AlertEngine` builds its rules there).

## Phases

Each phase gets its own spec, branch and PR, in this order:

1. **Per-device settings:** panels, hidden, stale-after. This is what the owner needs first,
   to set up a cycles panel on the greenhouse plug. The panel form offers only properties the
   device reports.
2. **Alerts:** defaults, rules and the notification cap.
3. **Units and retention.**
4. **Features:** `control` and `pairing`.

## Where these conflict

* **ADR-0017's switch was for one area.** A one-way switch per area leaves an install with
  some areas in the file and some in the database, and the admin has to track which. A single
  switch would move areas whose UI is not built yet.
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

## Open decisions

Settled in the spec of the phase that first needs them:

* Where UI-managed settings are stored, and how they are validated without the file's schema
  check (phase 1).
* One switch for everything, or one per area (phase 1).
* Whether the file keeps seeding a new install for each area, as it does for locations
  (phase 1).
* Whether the UI or the file wins when an operator edits a section the UI already manages, and
  how the operator learns the edit took no effect (phase 1).
* What happens to a database alert rule whose device or location is removed (phase 2).
* Whether `features` move to the UI at all, or stay in the file as the one opt-in that needs
  host access (phase 4).
