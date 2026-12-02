# Spec: hidden devices raise no alerts, and a restart applies that to open alerts

Status: spec, in review (issue #73).

**Audience:** whoever reviews PR #114, and later whoever changes how alert state is restored
at startup or how hiding a device reaches its alerts.

## Problem

- `AlertEngine.on_values` in `app/src/zbui/alerts.py` adds the built-in `battery-low` rule
  without checking `hidden`, so a hidden battery device raises battery-low alerts (#73).
  `config/zbui.example.yaml` documents `hidden: true` as "hide from UI and alerts".
- A change to `config/zbui.yaml` applies at the next start. `create_app` in
  `app/src/zbui/api/app.py` restores alert states with `AlertEngine.load`, but nothing returns
  to ok the alerts the new config no longer covers. `AlertEngine.rescope` does that, and only
  the database write paths call it (`DeviceSettingsAdmin`, `Layout`'s commit). So after a
  restart, a pending or firing alert of a device newly hidden in the config stays open, and
  `tick` keeps sending its reminders; a config-rule alert whose rule no longer matches its
  device (its `match` or the device's location edited) stays open the same way.

## Behavior

1. `on_values` evaluates no rule for a hidden device: no threshold or battery alert is raised
   for it. A reading from it still resolves its stale alert, as today.
2. At startup, once alert states are loaded and the notifier is listening, `create_app` calls
   `AlertEngine.rescope` once. Every pending or firing alert of a hidden device, and every
   config-rule alert whose rule no longer matches its device, returns to ok through
   `_transition`, with the usual resolved event and push for a firing one. This is what the
   same change made in the UI already does ([device-settings.md](device-settings.md), "Hiding
   a device returns each of its pending or firing alerts to ok").

## Scope

### In scope

Acceptance criteria, each a test in `app/tests/test_alerts.py`:

1. A device hidden in the config, reporting a battery level below `battery_low`, raises no
   event and leaves no active alert.
2. The same for a device hidden through `PATCH /api/v1/devices/{id}/settings` while device
   settings are managed in zbui.
3. A battery-low alert and an offline alert firing for a device, then a restart with that
   device hidden in the config: after startup neither is active, a `resolved` event is recorded
   for each, and a `tick` past the repeat interval sends no reminder.
4. A config-rule alert firing for a device, then a restart with the device moved to a location
   the rule's `match` does not cover: after startup it is not active.

### Out of scope

- Alert states whose rule was removed from the config: `rescope` and `active` already skip a
  state with no rule, and nothing here changes that.
- `tick`'s reminder loop checking `hidden` itself: with a hidden device's alerts returned to ok
  at startup and on every database write, it has nothing to remind about.

### Deferred

Nothing.

### Assumptions

- `rescope` runs after the notifier is attached, so a firing alert it resolves sends its push,
  as hiding through the UI does. The first start after upgrading sends one for each alert that
  was left open this way.
- `rules_for` stops checking `hidden`: both of its callers, `on_values` and `rescope`, check it
  first.
