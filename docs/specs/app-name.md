# Spec: the app's own name, set in config/zbui.yaml

Status: in progress.

**Audience:** whoever reviews this change, and later whoever adds UI text that names the app.
It says where the name comes from, where it is stored, and which text shows it.

**Constraints that pull against each other:**

* The owner asked (2026-12-06) that the name "zbui" be configurable "only from the yaml, and
  imported on db init", and then settled how a later edit applies: the file's value overrides
  and is stored; with no value in the file, the stored one is used. Every other area of the file
  stops being read once an admin moves it into zbui; this key never moves, so it is read at every
  start. Resolved: `app_name` is a top-level key of its own, outside `site`, which an admin can
  move into zbui and which is then ignored.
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
2. **Stored and read at every start.** At start, before the API serves:
   * when the file sets `app_name` and it differs from the stored value, or none is stored, the
     file's value is stored (key `app_name` in the `kv` table) with an audit row in the same
     transaction: actor `config/zbui.yaml`, action `app_name.set`, detail `{"value": "<name>"}`;
   * the name in force is the stored value, or "zbui" when none was ever stored.
   Removing the key from the file keeps the stored name. Nothing in the API or UI changes it.
3. **What carries it.** `GET /api/v1/site` answers `app_name`, the name in force.
4. **What shows it.** In the web app, once `/site` has loaded, every text that names the software
   uses `app_name` in place of "zbui": the About row's label; each area's "Manage … in zbui" button,
   dialog title, its "This copies … into zbui's database" line and its "… are managed in zbui now."
   announcement; "No word from zbui on this command/request"; and the other sentences that name the
   software ("zbui shows this device as", "Anyone who can reach zbui", "a device zbui does not
   know"). Text naming the command `./zbui`, the file `config/zbui.yaml` or an environment variable
   is unchanged. Before `/site` has loaded, the header and the tab title still read "zbui", since
   neither the site's name nor the app's is known yet.
5. **Server messages.** The API's refusals that name the software ("zbui keeps at most 200
   rules", "does not exist in zbui", "already managed in zbui", "already in zbui") drop the name
   rather than carry it: "at most 200 rules", "does not exist", "already managed here",
   "already set here". Log lines are unchanged.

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
   `NO_WORD` show the configured name. Component tests.
5. `make schema` and `make openapi` regenerated and committed; `make lint`, `make test`, the web
   checks and the TimescaleDB run pass; the running app with `app_name` set shows it in the
   About row.
6. CHANGELOG and README describe the key.

## Out of scope

* The static `<title>` in `web/index.html` and the service worker's fallback push title
  (`web/src/sw.ts`): both are precached files, and the app replaces the title with the site's
  name as soon as it loads.
* The API docs page's title ("zbui API"), Pomerium's pages and cookie, the MQTT client id, the
  command name and log lines.
* Editing the name in zbui.

## Deferred

None yet.

## Assumptions

* The key is `app_name`, top level, so moving `site` into zbui never makes the file's name
  ignored.
* The audit row's actor is `config/zbui.yaml`: no signed-in user made the change.
* The name takes `clean_text`'s limits, as a site's name and a device's label do.
