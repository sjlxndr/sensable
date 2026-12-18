# Spec: the site's default preferences and how the installed app presents itself

Status: implemented (PR #164).

**Audience:** whoever implements or reviews items N6 and T5 of
[the configurability plan](../plans/configurability.md) (decision D2), and later whoever adds
another setting to the Site settings section. It says what an admin can set, what it changes
for other users, what the API refuses, and what is left for later.

**Where the constraints conflict:**

* D2 puts N6 and T5 "straight to the database" with no file key, while ADR-0018 moves areas
  behind one-way switches. No conflict in practice: neither setting has a file key, so there is
  nothing to switch away from, and the built-in values are the defaults.
* "Admins set the site's defaults" (the owner's goal) against "each user sets their own":
  a default must not overwrite a choice a user made. Today a user's saved preferences are a full
  copy that includes every default (`patch_prefs` stores `patched_prefs`, which merges
  `DEFAULT_PREFS`), so for anyone who has saved once, no stored row says which values they
  chose. This spec stores only the keys a user sends from now on (Behavior 3), and strips the
  built-in defaults from rows saved before it, once (Behavior 4).
* T5 includes icons, and C6 asks that every setting earn its cost. Icons need an upload, size
  checks and resizing; they are deferred to their own decision (Deferred). Superseded:
  [app-icons.md](app-icons.md) settles them.

## Problem

1. **N6.** A new user's notification and display preferences come from `DEFAULT_PREFS` in
   `app/src/zbui/push.py`: notifications on, from `warning`, with resolved notices, critical
   ones kept until dismissed, the system theme, the browser's clock and a 24 hour range. Only
   a code change alters them.
2. **T5.** The installed app's name, description and theme color are fixed at build time
   (C8): `manifest` in `web/vite.config.ts`, and the `description` and `theme-color` meta tags
   in `web/index.html`. The page title already follows `site.name` (`document.title` in
   `web/src/App.svelte`); the manifest's name does not.

## Behavior

1. **Site defaults for preferences.** An admin sets the defaults for these preferences:
   `push.enabled`, `push.min_severity`, `push.resolved`, `push.sticky_critical`,
   `display.theme`, `display.clock` and `display.range_hours`, with the values the user's own
   schemas allow (`PushPrefs`, `DisplayPrefs`). Muted rules and locations are each user's own,
   and `units` has its own site setting (`units.temperature`, S3); neither has a default here,
   and the defaults' own schema refuses them. Only `display.clock` may be null (the browser's
   clock). The defaults are stored in the key-value table under `user_defaults`; with nothing
   stored, the built-in `DEFAULT_PREFS` apply, so a new install behaves as today.
2. **What a user gets.** A user's preferences are, key by key: what they saved, else the site
   default, else the built-in value. `merged_prefs` takes the defaults in force as well as the
   stored row, and its callers pass them: `GET /me` (`me`), both preference writes (`PATCH`
   through `patched_prefs`, and `PUT`, which today answers its body unmerged) and push
   delivery (`Notifier.on_alert`). A changed default applies to the next notification and the
   next `GET /me`. The values in force are held in memory by one service, loaded at start and
   replaced on each change, as `Features` holds its values.
3. **A user's saved preferences hold only their own choices.** `PATCH /me/preferences` stores
   the user's stored keys with the patch over them, without the defaults. `PUT
   /me/preferences` replaces them with the keys the body sends; today it stores the validated
   body, so keys it leaves out are stored at the schema's defaults (`PushPrefs`,
   `DisplayPrefs`), and from now on they follow the site's. Both answer the merged result
   (Behavior 2). This supersedes user-prefs.md, Behavior 1, on what `PATCH` and `PUT` store
   and answer and on `merged_prefs` filling every missing key from the built-in defaults.
4. **Rows saved before this change.** A migration removes, from every user's stored
   preferences, each of the keys in Behavior 1 whose stored value equals its built-in value in
   `DEFAULT_PREFS` (a copy of those values as they are at this migration, so a later change to
   the constant changes nothing it does; a key is compared when present, null included), and a
   `display` object left empty. Nothing a user sees changes at the upgrade, since no site
   default is stored yet; from then on a site default reaches every key a user had left at, or
   set back to, the built-in value. Muted rules and locations and `units` are untouched. The
   owner chose this on 2026-12-05 ("Strip once at upgrade") over leaving saved rows alone,
   which would leave every user who had saved once outside the defaults, and over a
   per-setting "use the site's default" control.
5. **Open pages follow.** A change publishes the `site` event; the web app then reloads
   `GET /me` with the site, so an open page applies new display defaults without a reload. A
   reload is not applied when it was sent or answered while a preference save (`savePrefs` in
   `web/src/lib/prefs.ts`) was unanswered, or when an edit began while it was in flight, so it
   cannot undo the change that save showed; the next `site` event or page load brings the
   defaults.
6. **How the installed app presents itself.** An admin sets the app's description (1 to 200
   characters, with no character in Unicode categories Cc, Cf, Zl or Zp) and its theme color
   (`#` and six hex digits, stored in lowercase), stored under `branding`; with nothing stored
   they are today's "Zigbee sensor monitoring and alerts" and `#0f1416`.
   * zbui serves `/manifest.webmanifest` from a route `create_app` registers for itself, so
     the SPA's catch-all neither shadows it nor needs a case for it, with `Cache-Control:
     no-cache` and type `application/manifest+json`. It is today's manifest: `id` `/` (fixed,
     so a change is never read as a new app), `start_url` and `scope` `/`, `display`
     `standalone`, `orientation` `any`, `background_color` `#0f1416`, and the three icons
     `web/public/icons` holds (192 and 512 pixels, and the 512 pixel maskable one; superseded
     by [app-icons.md](app-icons.md), which lists an admin's set when one is stored), with
     `name` and `short_name` the site name `GET /site` answers, and the description and theme
     color in force. Like today's file it needs no session: browsers fetch it without
     credentials, and Pomerium's public route for it stays.
   * The build no longer writes a manifest (`manifest: false` for `VitePWA` in
     `web/vite.config.ts`; the link tag in `web/index.html` stays), so the service worker does
     not precache it. A worker installed earlier answers its precached copy until the new one
     takes control, at the next load; offline, the manifest fetch fails, which affects only
     installing.
   * `GET /site` answers `branding: {description, theme_color}`, and the web app sets the
     `description` and `theme-color` meta tags from it, as `App.svelte` sets the title.
   * When an installed app shows a change is the platform's: Chrome and Android re-read the
     manifest on their own schedule, and iOS keeps what it copied at install.
7. **API.** `GET /api/v1/site/settings` (admin) answers `{user_defaults, branding}` with the
   values in force. `PATCH /api/v1/site/settings` (admin) takes either or both, each with any
   subset of its keys, and under one lock compares them with the values in force: for each key
   whose value differs it stores the merged result, in one transaction with one audit row per
   key (`site_settings.update`, target `user_defaults.push.min_severity` and so on, detail
   `{"value": ...}`), publishes `site`, and answers like `GET`. A patch whose every value is
   already in force writes nothing and publishes nothing.
8. **UI.** The Admin page has a **Site** section, for admins:
   * "Defaults for each user's preferences", with the same controls as the user's own
     Settings page for those keys, and a note that a value a user has saved is theirs.
   * "Installed app": a description field and a theme color picker, with a note that anyone
     who can reach zbui can read them, signed in or not, and that an installed app shows a
     change when its platform next reads the manifest.
   * Each group saves with its own **Save**; a refusal shows the API's reason beside the group
     and keeps what was typed; a saved change is announced in a status region; a reload on the
     `site` event keeps a group's unsaved edits.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to the two new routes; the
description and site name, which reach every user's browser, anyone who can fetch the public
manifest, and the operating system's app list.

**Accepted:**

* An admin can change other users' defaults, including turning notifications off or raising
  their minimum severity for users who have not saved those keys. An admin can already stop
  alerts more directly (the alerts switch, each built-in's on/off, a device's alerts off), so
  this adds no capability; every change is audited with who made it.
* The site name and the description are readable without a session, through the manifest,
  as the manifest's fixed name and description are today. The UI says so beside the field.

**Refused:**

1. A viewer or operator calling either route: 403, nothing written.
2. `PATCH` failing the existing CSRF check: 403, nothing written.
3. A body with an unknown key at any level (`muted_rules`, `muted_locations` and `units`
   included), a value of the wrong type or outside the allowed values (a severity or theme
   that does not exist, a `range_hours` not among the ranges), or null for any key but
   `display.clock`: 422, nothing written.
4. A theme color that is not `#` and six hex digits: 422, nothing written.
5. A description that is empty, longer than 200 characters, or holds a character in Unicode
   categories Cc, Cf, Zl or Zp: 422, nothing written.
6. The description reaching a page as markup: the manifest is serialized as JSON and the meta
   tag is set as an attribute value through the DOM, never as HTML.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

1. With nothing stored, `GET /me` and push delivery use `DEFAULT_PREFS`. API test.
2. A site default applies to a user who has not saved that key, and not to one who has: in
   `GET /me` and in push delivery (`min_severity`). API tests.
3. The migration strips built-in values from a stored row and keeps the rest, mutes and
   `units` included, and its downgrade leaves rows as they are. Migration test, on SQLite and
   TimescaleDB.
4. `PATCH` and `PUT /me/preferences` store only the keys sent and answer the merged result:
   after a default changes, a user who saved only `display.theme` gets the new default for the
   rest. API tests.
5. `PATCH /site/settings` stores, audits one row per changed key, publishes `site` once, and
   answers the values in force; a patch of values already in force writes and publishes
   nothing; two concurrent patches of different keys both apply; the color is stored in
   lowercase. API tests.
6. Each refusal in the Threat model, with nothing written. API tests that fail with the check
   removed.
7. `/manifest.webmanifest` answers, with no session and with or without the built PWA, the
   fields Behavior 6 lists, with `no-cache`; after a change it answers the new values with no
   restart. After `npm run build`, `web/dist` holds no manifest and `web/dist/sw.js` does not
   name one. API test, the build check, and the existing proxy check of public files.
8. The UI: both groups save, show refusals, keep unsaved edits across a reload and announce;
   the meta tags follow `GET /site`, a description holding markup set as the attribute's text
   with no element created; the section is not shown to an operator or viewer; the
   `site` event reloads `/me`, and a reload is not applied across an edit or an unanswered save
   (Behavior 5).
   Component tests.
9. e2e: an admin changes the default theme and the description; a user with no saved
   preferences sees the new theme, and the manifest answers the new description. With a
   screenshot.
10. Docs and checks: CHANGELOG, README, `docs/architecture.md` (the manifest row of the
   proxy table), the plan's N6 and T5 rows, user-prefs.md (Behavior 1), the `/events`
   description of the `site` event, `docs/api/openapi.json`, and this spec's Status line.

## Out of scope

* The `site` area itself (S1 site name and S2 time zone, D3), units (S3) and retention (S6),
  each with its own switch.
* U7, S8 and T3, which D2 puts in device and panel settings.
* A per-user "use the site's default" control.
* Showing other admins who last changed these settings; the audit log records it.

## Deferred

* T5's icons: settled by [app-icons.md](app-icons.md), drawn in the browser from one image
  ([#166](https://github.com/sjlxndr/sensable/issues/166)).

## Assumptions

* The Site settings page of D2 is a **Site** section of the Admin page, beside Features and
  Alerts, which already hold the site-wide settings.
* The migration is numbered after the newest on `main` when it is written (0009), and is
  renumbered to follow the alerts migrations if those merge first.
* One accessor, `site_name`, answers the site name to `GET /site`, the manifest and the test
  notification, which read `s.cfg.site.name` each today, so the `site` switch (D3) changes one
  place.
* Display defaults are included although the plan's N6 row names notifications only: the
  owner's goal reads "Each user sets their own notifications and display; admins set the
  site's defaults."
* `push.enabled` has a site default too: it is a real choice for a site whose users should opt
  in.
* `short_name` is the site name, as `name` is; a browser shortens a long one itself.
* The optimistic preference edit moves from `savePrefs` into `app.editPrefs`, which counts
  edits and unanswered saves (`app.prefsSaved` ends one); `reloadSite` applies a `/me` answer
  only under Behavior 5's conditions.
* Each group's **Save** sends every key of that group, so it overwrites a value another admin
  changed in that group while this admin's edits were unsaved; each change is audited.
* The e2e site config adds the example's commented `family@example.com` viewer (`run.sh`), the
  user with no saved preferences that criterion 9 needs.
