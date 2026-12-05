# Spec: per-user preferences for mutes, sticky alerts, time range, clock and theme

Status: draft.

**Audience:** whoever implements or reviews step 2 of
[the configurability plan](../plans/configurability.md) (items N1, N8, U2, U5 and T1, and
defect X3), and later whoever adds a per-user preference. It says which preferences a user
sets, where each is stored and enforced, and what the API refuses.

## Problem

A user's preferences are the `prefs` JSON on their row in the users table, read through
`merged_prefs` in `app/src/zbui/push.py` and written whole by `PUT /me/preferences`
(`PrefsIn` in `app/src/zbui/api/schemas.py`). Today they hold the temperature unit and the push
settings `enabled`, `min_severity` and `resolved`, each with a control on Settings
(`web/src/routes/Settings.svelte`). Five values have no per-user control:

1. **N1, defect X3.** `push.muted_rules` and `push.muted_locations` are accepted by the API and
   enforced in `Notifier.on_alert`, but nothing in the UI sets them. Nothing a viewer can call
   lists the alert rules, so the UI cannot offer them. A muted location matches only an alert
   whose device sits directly in it (`ev.location_id`), not in a location inside it.
2. **N8.** A critical alert's notification stays on screen until dismissed
   (`requireInteraction` in `web/src/sw.ts`), for every user.
3. **U2.** The Dashboard, Location and Device routes each start at 24 hours
   (`let hours = $state(24)`) and forget the range picked.
4. **U5.** `dateTime` in `web/src/lib/format.ts` follows the browser's locale, while the chart
   time axes and cursor use uPlot's default stamps, which are always 12-hour (`{h}:{mm}{aa}`).
   There is no choice of clock.
5. **T1.** Light or dark follows the operating system (`prefers-color-scheme` in
   `web/src/app.css` and `web/src/panels/kinds/chart/chart.css`), with no switch.

## Behavior

1. **Stored shape.** `PrefsIn` gains `push.sticky_critical` and a `display` object:

   | Key | Values | Default |
   |---|---|---|
   | `push.sticky_critical` | `true`, `false` | `true` |
   | `display.theme` | `"system"`, `"light"`, `"dark"` | `"system"` |
   | `display.clock` | `"12h"`, `"24h"`, `null` (the browser's locale decides) | `null` |
   | `display.range_hours` | `24`, `168`, `720`, `8760` (the hours of `RANGES` in `web/src/lib/ranges.ts`) | `24` |

   `merged_prefs` fills every missing key with its default, `display` included, so a user saved
   before this change reads back the defaults. `GET /me` returns the merged preferences.
   `PUT /me/preferences` keeps replacing the whole object, as it does today.
2. **Mutes are set on Settings.** Under Notifications, a "Mute" group lists one checkbox for
   each rule from `GET /alert-rules` (its name and severity) and one for each location in
   `/site`'s `locations`, shown as the location tree. Ticking or clearing one saves at once,
   like the other Settings controls. An id already in a mute list that names no current rule or
   location is kept as it is.
3. **`GET /alert-rules`** (viewer) returns the rules the alert engine holds, as `id`, `name`,
   `kind` and `severity`: the built-ins `offline` (left out when `alerts.defaults.offline` is
   false), `stale`, and `battery-low` (left out when `alerts.defaults.battery_low` is null),
   then each threshold rule in `alerts.rules` order. It returns nothing else about a rule.
4. **A muted location covers the locations inside it.** An alert is not pushed to a user who
   has muted the device's location or any location that contains it. This replaces the
   direct-location match in `Notifier.on_alert`.
5. **Sticky critical alerts are a preference.** The push message the server builds for each
   user carries `require_interaction`: true when the rule is critical, the event is not a
   resolution, and that user's `push.sticky_critical` is true; false otherwise. The service
   worker passes it to `showNotification` as `requireInteraction` and no longer decides it
   from the severity. Settings shows it as a checkbox, "Keep critical alerts on screen until I
   dismiss them", under "What to notify".
6. **The time range is remembered.** The Dashboard, Location and Device routes start at the
   user's `display.range_hours`. Picking a range on any of them saves it as
   `display.range_hours`, so every page and every browser the user signs in on starts there
   next time. The Device route uses the shared `TimeRange` component rather than its own copy
   of the buttons. If the save fails, the range still changes on the page, and a status message
   beside the buttons says it was not saved and why.
7. **The clock applies to every absolute time.** `display.clock` decides whether hours are
   12-hour or 24-hour in `dateTime` and in every chart's time axis and cursor legend. `null`
   follows the browser's locale in both, so a 24-hour locale's charts become 24-hour. Settings
   shows it under Display as "Clock": "Browser default", "12-hour", "24-hour". Relative times
   (`ago`) do not change.
8. **The theme applies to every style.** `display.theme` `"light"` or `"dark"` forces that
   palette, in the core styles and in every kind's, and the `color-scheme` the page reports to
   the browser follows it; `"system"` follows `prefers-color-scheme` as today. Each style
   sheet's dark palette stays written once, inside its `@media (prefers-color-scheme: dark)`
   block: a forced theme rewrites the media condition of those blocks in the page's style
   sheets (to one that always or never matches) rather than duplicating the palette under a
   second selector. Charts redraw with the new colors when the theme changes. Settings shows it
   under Display as "Theme": "System", "Light", "Dark". Until `/me` has loaded the page follows
   the system.

## Threat model

* **What crosses the boundary:** the body of `PUT /me/preferences`, sent by any signed-in user
  (viewer and up), and stored on that user's own row. `GET /alert-rules` sends rule metadata to
  any viewer.
* **Who controls it:** the signed-in user, or a page acting with their session.
  Cross-site requests are already refused by the CSRF check (`Origin` and `X-Requested-With`,
  `test_csrf` in `app/tests/test_api.py`), and a user writes only their own row (the route
  takes the user from the session, not the body).
* **What must be refused:**
  1. A `display.theme`, `display.clock` or `display.range_hours` outside the values in rule 1
     (422). The web client puts `range_hours` into chart requests and `theme` into the style
     sheets' media conditions, so neither may carry arbitrary text.
  2. An unknown key inside `display` (422), so a typo is not stored as a preference that does
     nothing.
  3. A non-boolean `push.sticky_critical` (422).
* **What is not a concern:** mute lists keep today's 200-entry cap and are only compared with
  ids, never rendered as markup or used as queries. `GET /alert-rules` returns names and
  severities that a viewer already receives through `GET /alerts` and `GET /alert-events`; it
  leaves out thresholds and matches.
* The repository's local suite runs `pip-audit`, `npm audit` and gitleaks
  ([ADR-0019](../adr/0019-local-suite-attested-before-merge.md)), so dependency and secret
  scanning are in place.

## Scope

### In scope (acceptance criteria)

1. `GET /me` for a user whose stored prefs predate this change returns every default in rule 1.
2. `PUT /me/preferences` with each new key set to a non-default value, then `GET /me`, returns
   those values.
3. `PUT /me/preferences` is refused with 422 for each of: `display.theme` `"blue"`,
   `display.clock` `"13h"`, `display.range_hours` `48`, an unknown key in `display`, and
   `push.sticky_critical` `"yes"`.
4. `GET /alert-rules` returns the built-ins and threshold rules in rule 3's order with exactly
   `id`, `name`, `kind` and `severity`, and leaves out `offline` and `battery-low` when the site
   config disables them.
5. A user who muted a location receives no push for an alert on a device in a location inside
   it, and still receives one for a device outside it.
6. The push message for a critical, firing alert carries `require_interaction: true` for a user
   with `sticky_critical` true and false for one with it false; a resolution and a warning carry
   false for both.
7. The service worker's notification options take `requireInteraction` from the message's
   `require_interaction` alone.
8. Settings lists a checkbox for each rule and each location, and ticking one sends a
   `PUT /me/preferences` with that id added to the matching mute list; clearing it removes it.
9. Settings sets `push.sticky_critical`, `display.clock` and `display.theme`.
10. The Dashboard, Location and Device routes start at `display.range_hours`, and picking a
    range saves it; a failed save leaves the picked range on the page and shows a status
    message.
11. `RANGES` in `web/src/lib/ranges.ts` and the values `display.range_hours` accepts in
    `docs/api/openapi.json` are the same set.
12. `dateTime` and the chart time stamps use 24-hour time for `"24h"`, 12-hour time for
    `"12h"`, and the locale's choice for `null`.
13. With `display.theme` `"dark"` on a system set to light, and `"light"` on a system set to
    dark, the page's computed `--bg` and a chart color (`--chart-1`) are the forced theme's,
    checked in a real browser. `"system"` follows the system both ways.
14. `docs/api/openapi.json` is regenerated, `web/src/lib/types.ts` matches the new shape, and
    `CHANGELOG.md` has an *Added* line for the preferences and a *Fixed* line for X3.

### Out of scope

* Site-wide defaults for a new user's preferences (plan item N6, step 4).
* A custom time range or other range choices (U1).
* Per-device or site-wide alert settings, including snooze (N9 to N14, step 3).
* Other unit families (U3) and the UI language (T6).
* An accent color or palette choice (T2).
* Remembering the theme in the browser so a forced theme applies before `/me` loads.

### Deferred

None yet.

### Assumptions

* U2's "remembered per user" means the last range picked is stored on the user and shared by
  the three routes, rather than a separate "default range" control on Settings.
* N8 is a single on or off for critical alerts, keeping today's behavior as the default, rather
  than a severity threshold.
* Muting a location covers the locations inside it (rule 4), because Settings shows mutes as a
  location tree; no UI has set `muted_locations` before, so no user relies on the narrower match.
* `stale` is always listed by `GET /alert-rules`, since a device's own `stale_after` can raise
  it when the site has no default.
* The theme rewrites `@media (prefers-color-scheme: dark)` conditions in the page's style
  sheets because `light-dark()` needs Safari 17.5 and the README supports iOS 16.4, and a second
  copy of each dark palette under an attribute selector would have to be kept in step by hand.
  Every kind's CSS is in the main bundle (`import.meta.glob` with `eager: true` in
  `web/src/panels/registry.ts`), so the sheets are all present when the theme is applied.
* A `null` clock makes charts follow the locale, which changes them from always 12-hour to
  24-hour for a 24-hour locale; that is what "follow the browser" in U5 describes.
