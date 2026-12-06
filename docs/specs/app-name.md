# Spec: the app's own name, set in config/zbui.yaml

Status: implemented (PR #184).

**Audience:** whoever reviews this change, and later whoever adds UI text that names the app.
It says where the name comes from, where it is stored, and which text shows it.

**Constraints that pull against each other:**

* The owner asked (2026-12-06) that the name "zbui" be configurable "only from the yaml, and
  imported on db init", and then settled how a later edit applies: the file's value overrides and is
  stored; with no value in the file, the stored one is used. Every area of the file an admin can
  move into zbui stops being read once moved; this key never moves, so it is read at every start, as
  `auth.admins` is. Resolved: `app_name` is a top-level key of its own, outside `site`, which an
  admin can move into zbui and which is then ignored.
* "The name" could mean the site's name, which is already shown in the header, the tab title,
  the installed app and notifications, and an admin edits in zbui. Resolved: this is the app's
  own name, the literal "zbui" the UI shows where it names the software rather than the site;
  the site's name is unchanged.
* The UI gets its text from `GET /site`, which loads after the page; the built `index.html`
  and the service worker are static and precached. Resolved: the text the app renders follows
  the name once `/site` has loaded; the static page title, shown until the site's name replaces
  it, and the service worker's fallback title stay "zbui" (Out of scope).

## Problem

The UI names the software "zbui" in about 40 places: the **About** row on Settings, every
"Manage … in zbui" switch and its dialog ("This copies these values into zbui's database"), the
"… are managed in zbui now." announcements, "No word from zbui on this command", and the header
before the site has loaded. An operator who runs it under another name has no way to change it.

## Behavior

1. **The key.** `app_name` in `config/zbui.yaml`: a string as `clean_text` in
   `app/src/zbui/text.py` accepts it (trimmed, 1 to 60 characters, no control characters), with
   no default in the file. `config/zbui.example.yaml` shows it commented out, and
   `config/zbui.schema.json` describes it.
2. **Stored and read at every start.** In `SiteSettings.start` (`app/src/zbui/site_settings.py`),
   which `build_services` runs before the API serves:
   * when the file sets `app_name` and it differs from the stored value, or none is stored, the
     file's value is stored (key `app_name` in the `kv` table, through `save_site_settings`,
     with `app_name` added to `SITE_SETTINGS_KEYS`) with an audit row in the same transaction:
     actor `config/zbui.yaml`, action `app_name.set`, detail `{"value": "<name>"}`;
   * the name in force is the stored value, or "zbui" when none was ever stored.
   Removing the key from the file keeps the stored name. Nothing in the API or UI changes it.
3. **What carries it.** `GET /api/v1/site` answers `app_name`, the name in force.
4. **What shows it.** In the web app, every user-visible text that names the software uses the
   name in force where it said "zbui": the About row's label on Settings; each switch's button,
   dialog title, "… into zbui's database" line and "… managed in zbui now." announcement; the
   pre-switch explanations ("Manage them in zbui instead", "until device settings are managed in
   zbui"); and the other sentences ("zbui shows this device as", "Anyone who can reach zbui",
   "a device zbui does not know", "from zbui", "zbui would refuse", "zbui sets"). The rule, not
   this list, is the requirement: a grep of `web/src` for "zbui" finds it only in code comments,
   test files, the command `./zbui`, the file `config/zbui.yaml`, environment variable names,
   the protocol value `X-Requested-With: zbui` (the CSRF check, which must not change), and the
   Out of scope items.
   * Components read the name from one place, `app.appName` in `web/src/lib/state.svelte.ts`:
     the site's `app_name`, or "zbui" before `/site` has loaded (or when it failed to), as the
     header's fallback already does.
   * `NO_WORD` in `web/src/lib/commands.ts` and `web/src/lib/maintenance.ts` become functions of
     the name, which their callers pass from `app.appName`; the tests that pin the old literal
     (`commands.test.ts`, `maintenance.test.ts`, `SetupDevices.test.ts`) change with them.
   * `Site` in `web/src/lib/types.ts` gains a required `app_name`, so every test fixture that
     builds a whole `Site` adds it.
5. **Server messages.** Every API refusal whose text names the software as "zbui" drops the name
   rather than carry it, for example "zbui keeps at most 200 rules" becomes "at most 200 rules",
   "does not exist in zbui" becomes "does not exist", "already managed in zbui" becomes "already
   managed here", and "zbui manages at most 1000 users" becomes "at most 1000 users". A refusal that
   names `config/zbui.yaml` keeps the file's name. Log lines and the OpenAPI descriptions, which
   only the API docs page shows (D8), are unchanged.

## Acceptance criteria

Criteria 1 to 4 are tests that fail before the change.

1. With `app_name: Garden Sense` in the file on a fresh database, `GET /site` answers it and one
   `app_name.set` audit row names `config/zbui.yaml`; a restart with the same value writes no
   second row.
2. With the key then removed from the file, a restart answers the stored name; with a
   different value, the new one and a second audit row.
3. With no key and nothing stored, `GET /site` answers "zbui". A value over 60 characters, empty
   after trimming, or with a control character fails config validation at start.
4. The web app: Settings' About row, one area's switch button, dialog and announcement, and
   both `NO_WORD` lines show the configured name, and "zbui" before `/site` has loaded.
   Component and unit tests.
5. The greps of Behaviors 4 and 5 (`rg -n '\bzbui\b' web/src` and the refusal texts under
   `app/src/zbui`) find only what those behaviors leave as it is; the PR description shows the
   command and its result.
6. `make schema` and `make openapi` regenerated and committed; `make lint`, `make test`, the web
   checks and the TimescaleDB run pass; the running app with `app_name` set shows it in the
   About row.
7. CHANGELOG and README describe the key. With no `app_name`, the default stays "zbui", so the
   e2e tests that click "Manage … in zbui" are unchanged.

## Out of scope

* The static `<title>` and `<noscript>` line in `web/index.html` and the service worker's fallback
  push title (`web/src/sw.ts`): all are precached files, and the app replaces the title with the
  site's name as soon as it loads.
* The API docs page's title ("zbui API") and the OpenAPI descriptions, Pomerium's pages and
  cookie, the MQTT client id, the CSRF header's value, the command name and log lines.
* Editing the name in zbui.

## Deferred

None yet.

## Assumptions

* The key is `app_name`, top level, so moving `site` into zbui never makes the file's name
  ignored.
* The audit row's actor is `config/zbui.yaml`: no signed-in user made the change.
* The name takes `clean_text`'s limits, as a site's name and a device's label do.
