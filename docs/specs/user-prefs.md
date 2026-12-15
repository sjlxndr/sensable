# Spec: per-user preferences for mutes, sticky alerts, time range, clock and theme

Status: implemented (PR #154).

Amended by [automation-not-followed.md](automation-not-followed.md): a fifth built-in alert,
`automation-not-followed`, which a user can mute.

Amended by [firmware-updates.md](firmware-updates.md): a fourth built-in alert, `firmware-update`.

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
   | `display.range_hours` | `6`, `24`, `168`, `720`, `8760` (the hours of `RANGES` in `web/src/lib/ranges.ts`) | `24` |

   `merged_prefs` fills every missing key with its default, merging `display` key by key as it
   already merges `push`, so a user saved before this change reads back the defaults.
   [site-settings.md](site-settings.md), Behavior 3, supersedes this rule on what `PATCH` and
   `PUT` store and answer, and on the defaults `merged_prefs` fills from: a site default comes
   before the built-in one. `GET /me`
   returns the merged preferences. `PUT /me/preferences` keeps replacing the whole object, as it
   does today, except that an unknown key inside `push`, which it used to drop, is now refused,
   as one at the top level or in `display` is.

   **`PATCH /me/preferences`** is new: it takes any subset of the same keys (`units`, and any
   keys of `push` and `display`), applies them over the user's merged preferences, and stores
   and returns the result. Every key is checked as `PUT` checks it, and an unknown key at any
   level is refused. The web client saves every preference with `PATCH`, sending only what
   changed, so a save from a tab that loaded earlier does not undo a change made since in
   another tab or browser. Two saves the server handles at the same moment still race, each
   reading the stored preferences before the other writes, and the later write wins.

   The client shows each change at once and does not apply the saved preferences the server
   answers with, so an answer arriving after a later change cannot undo it, and a second mute
   ticked before the first save answers keeps the first. A failed save leaves the change shown
   and says it was not saved.
2. **Mutes are set on Settings.** Under Notifications, a "Mute" group lists one checkbox for
   each rule from `GET /alert-rules` (its name and severity) and one for each location in
   `/site`'s `locations`, shown as the location tree. Ticking or clearing one saves at once,
   like the other Settings controls. An id already in a mute list that names no current rule or
   location is kept as it is. A refused save (a list over the 200-entry cap) shows the API's
   message in Settings' status line, as the other controls' failures do.
3. **`GET /alert-rules`** (viewer) returns the rules the alert engine holds, as `id`, `name`,
   `kind` and `severity`: the built-ins `offline` (left out when `alerts.defaults.offline` is
   false), `stale`, and `battery-low` (left out when `alerts.defaults.battery_low` is null),
   then each threshold rule in `alerts.rules` order. It returns nothing else about a rule. The
   two left out match `_site_on` in `app/src/zbui/alerts.py`, the check `_builtin_on` makes
   before raising them.
4. **A muted location covers the locations inside it.** An alert is not pushed to a user who
   has muted the device's location or any location that contains it. This replaces the
   direct-location match in `Notifier.on_alert`. The alert engine, which already holds the live
   `Layout`, puts the device's location and its ancestors (`Layout.ancestors`) on the
   `AlertEvent`, and the notifier compares the mute list with that set; the notifier gets no
   location tree of its own, so database-managed locations work as config ones do.
5. **Sticky critical alerts are a preference.** The push message the server builds for each
   user carries `require_interaction`: true when the rule is critical, the event is not a
   resolution, and that user's `push.sticky_critical` is true; false otherwise. `render` stays
   per alert; `on_alert` adds the key to each user's copy. The service worker passes
   `requireInteraction: true` to `showNotification` only when the message's
   `require_interaction` is `true`, and no longer decides it from the severity; a message
   without the key (the test notification, or one sent before an upgrade) is not sticky.
   Settings shows it as a checkbox, "Keep critical alerts on screen until I dismiss them",
   under "What to notify".
6. **The time range is remembered.** The Dashboard, Location and Device routes start at the user's
   `display.range_hours` (routes render only once `/site` and `/me` have both loaded, `load` in
   `web/src/lib/state.svelte.ts`, so there is no 24-hour first render). Picking a range on any of
   them saves it as `display.range_hours`, so every page and every browser the user signs in on
   starts there next time. The shared `TimeRange` component makes the save and owns its status line,
   and the Device route uses it rather than its own copy of the buttons. If the save fails, the
   range still changes on the page, and the component's status line says it was not saved and why.
   The ranges run from 6 hours (owner, 2026-12-06) to a year. Each button shows a short label (6 h,
   24 h, 7 d, 30 d, 1 y) so all five fit on one line on a phone, and is named in full (`label` in
   `web/src/lib/ranges.ts`), which begins with that short label (owner, 2026-12-06).
7. **The clock applies to every absolute time.** `display.clock` decides whether hours are
   12-hour or 24-hour in `dateTime` and in every chart's time axis and cursor legend. `null`
   follows the browser's locale in both, so a 24-hour locale's charts become 24-hour; uPlot
   knows no locale, so for charts `null` resolves through the locale's hour cycle: `hourCycle`
   from `Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions()`, which reports
   none without an `hour` option. Both charts, `web/src/components/Chart.svelte` and
   `web/src/panels/kinds/chart/Full.svelte`, pass one date-formatter factory from
   `web/src/lib/chart.ts` as uPlot's `fmtDate`, and redraw when the clock changes. Settings
   shows it under Display as "Clock": "Browser default", "12-hour", "24-hour". Relative times
   (`ago`) do not change.
8. **The theme applies to every style.** `display.theme` `"light"` or `"dark"` forces that
   palette, in the core styles and in every kind's, and the `color-scheme` the page reports to
   the browser follows it; `"system"` follows `prefers-color-scheme` as today. Each style
   sheet's dark palette stays written once, inside its `@media (prefers-color-scheme: dark)`
   block: a forced theme rewrites the media condition of those blocks in the page's style
   sheets (to one that always or never matches) rather than duplicating the palette under a
   second selector. Each rewritten rule's original condition is kept, so choosing `"system"`
   puts it back. A theme change bumps `app.scheme`, the counter the charts already watch for a
   system change, so they redraw with the new colors. Settings shows it under Display as
   "Theme": "System", "Light", "Dark". Until `/me` has loaded the page follows the system.

## Threat model

* **What crosses the boundary:** the body of `PUT` and `PATCH /me/preferences`, sent by any
  signed-in user (viewer and up), and stored on that user's own row. `GET /alert-rules` sends
  rule metadata to any viewer.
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
  3. A non-boolean `push.sticky_critical` (422). Pydantic's default `bool` accepts `"yes"`,
     `"on"` and `1`, so the field is strict (`StrictBool`).
  4. `GET /alert-rules` without a signed-in user (401), as `GET /site` refuses one.
  5. A `PATCH /me/preferences` key outside `PUT`'s shape, at any level (422), under the same
     CSRF check as `PUT`.
* **What is not a concern:** mute lists keep today's 200-entry cap and are only compared with
  ids, never rendered as markup or used as queries. `GET /alert-rules` shows every viewer the
  name, kind and severity of each rule, including rules that have never fired, which
  `GET /alerts` and `GET /alert-events` show only once one has; a rule's name and severity are
  not sensitive, and thresholds and matches are left out.
* The repository's local suite runs `pip-audit`, `npm audit` and gitleaks
  ([ADR-0019](../adr/0019-local-suite-attested-before-merge.md)), so dependency and secret
  scanning are in place.

## Scope

### In scope (acceptance criteria)

1. `GET /me` for a user whose stored prefs predate this change returns every default in rule 1.
2. `PUT /me/preferences` with each new key set to a non-default value, then `GET /me`, returns
   those values.
3. `PUT` and `PATCH /me/preferences` are each refused with 422 for: `display.theme` `"blue"`,
   `display.clock` `"13h"`, `display.range_hours` `48` and `"24"`, an unknown key in
   `display`, `push.sticky_critical` `"yes"`, and an unknown key at the top level and in
   `push`.
4. `PATCH /me/preferences` with only `display.range_hours` leaves every other stored
   preference, mute lists included, as it was, and returns the merged result.
5. `GET /alert-rules` returns the built-ins and threshold rules in rule 3's order with exactly
   `id`, `name`, `kind` and `severity`, leaves out `offline` and `battery-low` when the site
   config disables them, and answers 401 without a signed-in user.
6. A user who muted a location receives no push for an alert on a device in a location inside
   it, and still receives one for a device outside it; the parametrized mute test in
   `app/tests/test_locations.py` (`prefs = {"push": {"muted_locations": muted}}`) is extended
   to a muted parent location.
7. The push message for a critical, firing alert carries `require_interaction: true` for a user
   with `sticky_critical` true and false for one with it false; a resolution and a warning carry
   false for both.
8. The service worker's notification options take `requireInteraction` from the message's
   `require_interaction` alone.
9. Settings lists a checkbox for each rule and each location, and ticking one sends a
   `PATCH /me/preferences` with that id added to the matching mute list; clearing it removes
   it.
10. Settings sets `push.sticky_critical`, `display.clock` and `display.theme`, each with a
    `PATCH` carrying only that key.
11. The Dashboard, Location and Device routes start at `display.range_hours`, and picking a
    range saves it; a failed save leaves the picked range on the page and shows a status
    message.
12. `RANGES` in `web/src/lib/ranges.ts` and the values `display.range_hours` accepts in
    `docs/api/openapi.json` are the same set.
13. `dateTime` and the date-formatter factory in `web/src/lib/chart.ts` (applied to uPlot's
    axis and legend templates) give 24-hour time for `"24h"`, 12-hour time for `"12h"`, and
    the locale's choice for `null`, tested with a 12-hour and a 24-hour locale.
14. With `display.theme` `"dark"` on a system set to light, and `"light"` on a system set to
    dark, the page's computed `--bg` and a chart color (`--chart-1`) are the forced theme's,
    and `"system"` follows the system both ways, checked with Playwright in Chromium and in
    WebKit (the engine of the iOS Safari the README supports). Changing the theme bumps
    `app.scheme` (unit test).
15. `docs/api/openapi.json` is regenerated, `web/src/lib/types.ts` matches the new shape, and
    `CHANGELOG.md` has an *Added* line for the preferences and a *Fixed* line for X3.

### Out of scope

* Site-wide defaults for a new user's preferences (plan item N6, step 4).
* A custom time range or other range choices (U1).
* Per-device or site-wide alert settings, including snooze (N9 to N14, step 3).
* Other unit families (U3) and the UI language (T6).
* An accent color or palette choice (T2).
* Remembering the theme in the browser so a forced theme applies before `/me` loads.
* The `theme-color` meta tag in `web/index.html`, fixed at the dark background today whatever
  the system theme (T5 makes it a site setting).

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
* The web client moves to `PATCH` for every save (rule 1) rather than re-reading `/me` before
  each `PUT`, because range picks now save from three routes and a stale tab's full `PUT` would
  undo mutes made elsewhere. `PUT` stays, unchanged, for API clients.
* Under `vite dev`, a hot reload of a style sheet replaces it with the original media
  conditions, so a forced theme lapses until the next theme change or reload; built pages do
  not hot reload.
* A `null` clock makes charts follow the locale, which changes them from always 12-hour to
  24-hour for a 24-hour locale; that is what "follow the browser" in U5 describes.
