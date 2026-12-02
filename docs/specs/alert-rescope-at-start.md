# Spec: hidden devices raise no alerts, and a restart applies that to open alerts

Status: implemented (PR #114).

**Audience:** whoever reviews PR #114, and later whoever changes how alert state is restored
at startup or how hiding a device reaches its alerts.

## Problem

- Before this PR, `AlertEngine.on_values` in `app/src/zbui/alerts.py` added the built-in
  `battery-low` rule without checking `hidden`, so a hidden battery device raised battery-low
  alerts (#73). `config/zbui.example.yaml` documents `hidden: true` as "hide from UI and
  alerts". The PR's first commit makes `on_values` return for a hidden device.
- With that return, nothing evaluates a hidden device's threshold or battery alerts any more,
  so only `AlertEngine.rescope` returns them to ok. Only the database write paths call it
  (`DeviceSettingsAdmin.import_`, `DeviceSettingsAdmin.update_settings` and
  `Locations._commit`). A change to `config/zbui.yaml` applies at the next start, and
  `build_services` in `app/src/zbui/api/app.py` restores alert states with `AlertEngine.load`
  but never calls `rescope`. So after a restart, an alert of a device newly hidden in the
  config stays open: a firing one keeps sending reminders from `tick`, and a pending one still
  goes to firing once its hold time passes. A config-rule alert whose rule no longer matches
  its device (the rule's `match` or the device's location edited) stays open the same way.
  Before the first commit, a battery-low alert in that state at least resolved on the device's
  next good reading.

## Behavior

1. `on_values` evaluates no rule for a hidden device: no threshold or battery alert is raised
   for it, and a reading from it resolves none of its threshold or battery alerts. Those are
   returned to ok by `rescope`, when the device is hidden through the UI or, by 2, at the next
   start.
2. `build_services` calls `AlertEngine.rescope` once, after `alerts.load()` and after
   `notifier.on_alert` joins `alerts.listeners`, and before it returns, so before ingest and
   the alert loop start. Device settings and locations are loaded by then
   (`DeviceSettingsAdmin.start`, `Locations.start`), so `rescope` reads `hidden` and each
   device's location from whichever source holds them, the config or the database. Every
   pending or firing alert of a hidden device, and every pending or firing config-rule alert
   whose rule no longer matches its device, returns to ok through `_transition`: a pending one
   silently, a firing one with the usual `resolved` event, which is stored in `alert_events`,
   published on the bus and pushed. This is what the same change made in the UI already does
   ([device-settings.md](device-settings.md), "Hiding a device returns each of its pending or
   firing alerts to ok").

## Scope

### In scope

Acceptance criteria, each a test in `app/tests/test_alerts.py`. A restart is a second
`create_app` on the same `Settings`, so the same database, with the second app's `SiteConfig`
as stated; the first app is closed before it starts.

1. A device hidden in the config, reporting a battery level below `battery_low`, raises no
   event and leaves no active alert (`test_a_hidden_battery_device_raises_no_battery_low`, in
   the PR's first commit).
2. The same for a device hidden through `PATCH /api/v1/devices/{id}/settings` after the device
   settings switch.
3. For `outdoor_th`, battery-low, offline and stale alerts firing, and for `greenhouse_th` the
   "Greenhouse too cold" alert pending, made in that order: `outdoor_th`'s low battery reading
   and offline message, a `tick` three hours on that fires its stale alert, and only then a cold
   reading from `greenhouse_th`, so that no stale alert fires for it and the tick does not
   take its alert to firing. Then a restart with both devices hidden in the config. After
   startup none is active, a `resolved` event is stored for each of the three firing alerts and
   none for the pending one, and a `tick` two hours after the real clock (`rescope` stamps
   `utcnow()`) sends no event.
4. After the device settings switch, a device hidden in the database with a battery-low alert
   still firing (as one hidden before this PR could be, written to the alert states directly);
   then a restart. After startup it is not active and a `resolved` event is stored.
5. The "Greenhouse too cold" alert firing for `greenhouse_th`, then a restart with
   `greenhouse_th` moved to `porch` in the config. After startup it is not active.
6. In criterion 3's restart, `Notifier.on_alert` receives the three `resolved` events during
   startup, which shows `rescope` runs after the notifier is attached.

### Out of scope

- Alert states whose rule was removed from the config: `rescope`, `active` and `tick` already
  skip a state with no rule, and nothing here changes that.
- `tick`'s reminder loop checking `hidden` itself: with a hidden device's alerts returned to ok
  at startup and on every database write, it has nothing to remind about.
- `rules_for`'s own `hidden` check stays, though both its callers check `hidden` first:
  [device-settings.md](device-settings.md) names it as one of the readers of `hidden`.

### Deferred

Nothing.

### Assumptions

- `rescope` runs after the notifier is attached, so a firing alert it resolves goes to
  `Notifier.on_alert`, as hiding through the UI does. On the first start after upgrading, that
  is each alert left open this way, hidden device or rule that no longer matches. Each user
  gets a push for it as their push preferences allow, and pushes beyond
  `alerts.max_notifications_per_hour` are suppressed and summarized, as for any alert.
- Startup waits for those pushes: `build_services` is awaited before the app serves, and pushes
  go one at a time, each with a 10-second timeout on connecting to its endpoint and another on
  reading its answer. Hiding through the UI waits the same way inside its request. This happens
  only when a restart finds such alerts open.
- A CHANGELOG line under Fixed says a restart now resolves these alerts, pushed as each user's
  push settings allow.
