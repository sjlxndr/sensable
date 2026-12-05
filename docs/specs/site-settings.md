# Spec: the site's default preferences and how the installed app presents itself

Status: draft.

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
  chose. This spec stores only the keys a user sends from now on (Behavior 3) and leaves
  existing rows as they are (Assumptions).
* T5 includes icons, and C6 asks that every setting earn its cost. Icons need an upload, size
  checks and resizing; they are deferred to their own decision (Deferred).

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
   `display.theme`, `display.clock` and `display.range_hours`, with the same values
   `PUT /me/preferences` accepts. Muted rules and locations are each user's own, and
   `units` has its own site setting (`units.temperature`, S3); neither has a default here.
   They are stored in the key-value table under `user_defaults`; with nothing stored, the
   built-in `DEFAULT_PREFS` apply, so a new install behaves as today.
2. **What a user gets.** A user's preferences are, key by key: what they saved, else the site
   default, else the built-in value. This is what `GET /me` answers and what push delivery
   reads (`merged_prefs` callers), so a changed default applies to the next notification and
   to the next `GET /me`.
3. **A user's saved preferences hold only their own choices.** `PATCH /me/preferences` stores
   the user's stored keys with the patch over them, without the defaults, and answers the
   merged result as today. `PUT /me/preferences` replaces them with the keys the body sends;
   today it stores the validated body, so keys it leaves out are stored at the schema's
   defaults (`PushPrefs`, `DisplayPrefs`), and from now on they follow the site's.
4. **Open pages follow.** A change publishes the `site` event; the web app then reloads
   `GET /me` with the site, so an open page applies new display defaults without a reload.
5. **How the installed app presents itself.** An admin sets the app's description (1 to 200
   characters, one line) and its theme color (`#rrggbb`), stored under `branding`; with
   nothing stored they are today's "Zigbee sensor monitoring and alerts" and `#0f1416`.
   * zbui serves `/manifest.webmanifest` itself, with `Cache-Control: no-cache`: today's
     manifest, with `name` and `short_name` from `site.name` and the description and theme
     color in force. The build no longer writes one, and the service worker does not precache
     it.
   * `GET /site` answers `branding: {description, theme_color}`, and the web app sets the
     `description` and `theme-color` meta tags from it, as `App.svelte` sets the title.
   * Icons and the background color stay as built.
6. **API.** `GET /api/v1/site/settings` (admin) answers `{user_defaults, branding}` with the
   values in force. `PATCH /api/v1/site/settings` (admin) takes either or both, each with any
   subset of its keys, stores the merged result in one transaction with one audit row per key
   that changed (`site_settings.update`, target `user_defaults.push.min_severity` and so on,
   detail `{"value": ...}`), publishes `site`, and answers like `GET`. A patch that changes
   nothing writes nothing and publishes nothing.
7. **UI.** The Admin page has a **Site** section, for admins:
   * "Defaults for each user's preferences", with the same controls as the user's own
     Settings page for those keys, and a note that a user's own choice wins.
   * "Installed app": a description field and a theme color picker.
   * Each group saves with its own **Save**; a refusal shows the API's reason beside the group
     and keeps what was typed; a saved change is announced in a status region.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to the two new routes, and the
description an admin types, which reaches every user's browser and the operating system's app
list through the manifest. Whoever holds an admin session controls both, including someone
with a stolen one.

**Accepted:** an admin can change other users' defaults and the app's description and color.
Users' own choices still win, every change is audited with who made it, and none of these
widens what anyone can do.

**Refused:**

1. A viewer or operator calling either route: 403, nothing written.
2. `PATCH` failing the existing CSRF check: 403, nothing written.
3. A body with an unknown key at any level, a value of the wrong type or outside the allowed
   values (a severity or theme that does not exist, `range_hours` that is not one of the
   ranges): 422, nothing written.
4. A theme color that is not `#` and six hex digits: 422, nothing written.
5. A description that is empty, longer than 200 characters, or holds a control character
   (a newline included): 422, nothing written.
6. The description reaching a page as markup: the manifest is serialized as JSON and the meta
   tag is set as an attribute value through the DOM, never as HTML.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

1. With nothing stored, `GET /me` and push delivery use `DEFAULT_PREFS`. API test.
2. A site default applies to a user who has not saved that key, and not to one who has: in
   `GET /me` and in push delivery (`min_severity`). API tests.
3. `PATCH` and `PUT /me/preferences` store only the keys sent: after a default changes, a user
   who saved only `display.theme` gets the new default for the rest. API tests.
4. `PATCH /site/settings` stores, audits one row per changed key, publishes `site` once, and
   answers the values in force; an unchanged patch writes and publishes nothing. API tests.
5. Each refusal in the Threat model, with nothing written. API tests that fail with the check
   removed.
6. `/manifest.webmanifest` answers the site name, the description and theme color in force,
   and today's other fields, with `no-cache`; after a change it answers the new values with no
   restart. The service worker's precache list has no manifest. API test and a check of the
   build output.
7. The UI: both groups save, show refusals and announce; the meta tags follow `GET /site`; the
   section is not shown to an operator or viewer; the `site` event reloads `/me`. Component
   tests.
8. e2e: an admin changes the default theme and the description; a user who never saved a theme
   sees the new one, and the manifest answers the new description. With a screenshot.
9. Docs: CHANGELOG, README, `docs/architecture.md`, the plan's N6 and T5 rows.

## Out of scope

* The `site` area itself (S1 site name and S2 time zone, D3), units (S3) and retention (S6),
  each with its own switch.
* U7, S8 and T3, which D2 puts in device and panel settings.
* A per-user "use the site's default" control, and rewriting rows saved before this change.
* Showing other admins who last changed these settings; the audit log records it.

## Deferred

* T5's icons: an upload needs a decision on resizing (a server-side image library in the app
  image, or one upload per size) before it is specified.

## Assumptions

* The Site settings page of D2 is a **Site** section of the Admin page, beside Features and
  Alerts, which already hold the site-wide settings.
* Preferences saved before this change keep every value they hold, defaults included, since no
  stored row says which values the user chose.
* Display defaults are included although the plan's N6 row names notifications only: the
  owner's goal reads "Each user sets their own notifications and display; admins set the
  site's defaults."
* `push.enabled` has a site default too: it is a real choice for a site whose users should opt
  in.
* `short_name` is the site name, as `name` is; a browser shortens a long one itself.
