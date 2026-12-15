# Spec: the site name and time zone move into zbui

Status: implemented (PR #167).

Amended by [scheduled-events.md](scheduled-events.md): the site area gains an optional latitude and
longitude, which move with the name and time zone. The PR that implements it lists the passages
here it edited.

**Audience:** whoever implements or reviews items S1 and S2 of
[the configurability plan](../plans/configurability.md) (decision D3), and later whoever moves
another area of `config/zbui.yaml` behind its switch. It says what moves, how, what the API
refuses, and what an admin sees.

**Where the constraints conflict:**

* ADR-0018 left `site` in the file; D3 moves it, superseding that exclusion. ADR-0018 already
  records the supersession in its opening note, so this spec only follows it.
* `tests/e2e/proxy.sh` proves that `./zbui up` reloads `config/zbui.yaml` by changing
  `site.name` and reading it back from `GET /api/v1/site`. After the switch a file edit no
  longer changes the name. No conflict in practice: the proxy test never switches, and before the
  switch the file sets the name as today.
* "The UI shows controls, not explanations of where settings used to live" (the owner's goal)
  against a switch that has to say what it moves. Before the switch the group says where the
  values come from, as the Features and Alerts sections do; after it, only the controls.

## Problem

1. **S1.** `site.name` in `config/zbui.yaml` (`Site` in `app/src/zbui/config.py`) names the site
   in the page title and the header's home link (`web/src/App.svelte`, both from `GET /site`),
   the installed app (the manifest's `name` and `short_name`), and the test notification's
   title. `Services.site_name` in `app/src/zbui/api/app.py` answers it to all
   three; `create_app`'s "zbui started" log line reads `cfg.site.name` directly.
2. **S2.** `site.timezone` sets the zone every page shows times in. `GET /api/v1/site` answers it
   (`get_site` in `app/src/zbui/api/routes.py`, `s.cfg.site.timezone`); storage and the API stay
   UTC.
3. Each takes a file edit and `./zbui up`. `Plan.timezone` in `app/src/zbui/setup.py` copies the
   zone (from `TZ`, else the file) and nothing reads it (C2).
4. The app image's zone database lacks names browsers use. Python's `ZoneInfo` in the image
   (`python:3.13-slim` on Debian trixie, with Debian's `tzdata` but not `tzdata-legacy`, and no
   `tzdata` Python package) refuses 18 of the 418 names that `Intl.supportedValuesOf('timeZone')`
   lists in Node, among them `Asia/Calcutta`, `Europe/Kiev` and `America/Buenos_Aires`: Debian
   moved those link names into `tzdata-legacy`. It accepts `Factory` and `localtime`, which
   `Intl` cannot format, so a page given one throws on every time it shows (`dateTime` in
   `web/src/lib/format.ts`).

## Behavior

1. **The `site` area.** The name and the time zone are one area with one one-way switch from
   the file to zbui's database, as ADR-0018 decided for each area. Until the switch they come
   from `config/zbui.yaml` as today; after it the database sets both and the file does not.
2. **The switch.** `GET /api/v1/site/import` answers what the switch would copy,
   `{"name": str, "timezone": str}`, the values in force, and writes nothing. `POST
   /api/v1/site/import` stores them and marks the area switched in one transaction with one
   audit row (`site.import`, the copied values as detail), publishes the `site` event, and
   answers the copied values. Both answer 409 once the area is switched. The `POST` takes the
   lock `PATCH /site/settings` takes, so of two concurrent switches one answers 409.
3. **After the switch the file is ignored.** At start, the app logs a warning when
   `config/zbui.yaml` holds a `site` section (`"site" in cfg.model_fields_set`), naming what it
   ignores.
4. **Reading.** `GET /api/v1/site/settings` gains `site: {name, timezone}`, the values in force,
   and `site_source`: `"config"` before the switch, `"database"` after. `GET /api/v1/site`
   answers the values in force as `name` and `timezone`, for every role, as today.
5. **Changing.** `PATCH /api/v1/site/settings` takes `site` with either or both of `name` and
   `timezone`, alongside `user_defaults` and `branding`. Before the switch a body holding `site`
   answers 409 and writes nothing, the other keys included; the body is validated first, so an
   invalid one answers 422 even then. After it, each changed key writes one audit row
   (`site_settings.update`, target `site.name` or `site.timezone`, detail `{"value": ...}`) in
   the transaction that stores the values, as for the other keys (site-settings.md, Behavior
   7), and the change publishes `site` once.
   * `name`: 1 to 100 characters, none in Unicode categories Cc, Cf, Zl or Zp, as the app's
     description.
   * `timezone`: exactly `UTC`, or a name containing `/` (`Europe/Paris`,
     `America/Argentina/Salta`, `Etc/GMT+5`) that does not start with `posix/` or `right/` and
     that the app's zone database loads (`ZoneInfo`). This leaves out `Factory`, `localtime` and
     `posixrules`, which `Intl` cannot format, and bare names such as `GMT`, which `UTC` covers.
     The app depends on the `tzdata` package (`tzdata>=2026.6`), so the database knows every
     name in Node's list at this writing (Problem 4): with it, each of the 418 loads. A browser
     whose list is newer than the package can offer a name the API refuses; the refusal is shown
     beside the group.

     One function holds this rule, and the file's validator (`Site` in `app/src/zbui/config.py`,
     today `ZoneInfo` alone) uses it too, so the switch never copies a zone `PATCH` would refuse.
     A file naming `GMT`, `EST` or `Factory` now fails `./zbui check` and the app's start, with
     a message stating the rule (`UTC`, or a zone name such as `America/Chicago`).
   * Neither may be null, and `site` takes no other key but `latitude` and `longitude`, which may be
     null ([scheduled-events.md](scheduled-events.md), Behavior 1). A body holding `site`, even
     `{}`, counts as holding it for the 409 before the switch.
6. **Effects.** Every reader takes the value in force at the time of the request, with no
   restart: `site_name` (the title through `GET /site`, the manifest, the test notification), the
   start log line, and `GET /site`'s `timezone`. Open pages reload `GET /site` on the `site`
   event, as today, so the title and every time shown follow at once.
7. **Setup.** `Plan.timezone` and its assignment are removed from `app/src/zbui/setup.py`. Setup
   reads nothing else of `site`, and the stack's `TZ` in `.env` is untouched.
8. **The UI.** The Admin page's Site section gains a "Name and time zone" group (with the location,
   "Name, time zone and location", and every string naming it to match:
   [scheduled-events.md](scheduled-events.md), Behavior 1), first in the section.
   * Before the switch it shows the name and zone in force and says they come from
     `config/zbui.yaml`, with "Manage name and time zone in zbui". That opens a confirmation
     listing the values to be copied and saying the switch is one-way.
   * After it, a Name field and a Time zone list: `UTC` first, then the browser's zone names
     (`Intl.supportedValuesOf('timeZone')`, which omits `UTC`), and the zone in force when the
     list lacks it. **Save** works as in the section's other groups (site-settings.md,
     Behavior 8): a refusal is shown beside the group with what was typed kept, a save is
     announced, and a reload on the `site` event keeps unsaved edits.

## Threat model

**What crosses the boundary:** requests from signed-in browsers to the two new routes and to
`PATCH /site/settings`. The name reaches every user's page title, the test notification, the
operating system's app list, and anyone who can fetch the public manifest.

**Accepted (D3):** an admin session can rename the site and change every user's displayed zone,
which before this change took host access to `config/zbui.yaml`. It gives no one a capability
over devices, alerts or users, and each change is audited with who made it.

**A new dependency:** the `tzdata` package from PyPI, other people's code in the app image. It
is data only (the IANA zone files, published by the Python Software Foundation), and the local
suite's `pip-audit` scans it with the rest.

**Refused:**

1. A viewer or operator calling `GET` or `POST /site/import`: 403, nothing written.
2. `POST /site/import` failing the existing CSRF check: 403, nothing written.
3. `POST /site/import` after the switch, and a `PATCH` holding `site` before it: 409, nothing
   written.
4. A `site` object with a name that is empty, longer than 100 characters, or holds a character
   in Unicode categories Cc, Cf, Zl or Zp; a zone that Behavior 5's rule refuses (`Factory`,
   `localtime`, `posixrules`, `GMT`, `posix/Europe/Paris`, `America`, `Etc/GMT+13`); null for
   either; a value that is not a string; or another key: 422, nothing written.
5. The name reaching a page as markup: it is serialized as JSON in the manifest, and the web
   app sets it as text (`document.title`, and Svelte's text interpolation in the header), never
   as HTML. An API test sends a name holding markup and reads it back from the manifest as the
   same string; on the web side, `test_web_renders_no_markup_from_strings` in
   `app/tests/test_rename.py` already fails on any `{@html` or `innerHTML` in `web/src`.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## Acceptance criteria

Criteria 1 to 6 are tests that fail before the change.

1. Before the switch, `GET /site`, `GET /site/settings` and `GET /site/import` answer the file's
   name and zone, and `site_source` is `"config"`.
2. `POST /site/import` stores both, writes one `site.import` row, publishes `site`, and from then
   `site_source` is `"database"`; a second `POST` answers 409; of two concurrent switches one
   answers 409 and one row is written.
3. After the switch, a changed file no longer changes the name or zone across a restart, and
   the warning of Behavior 3 is logged.
4. `PATCH` changes each key with one audit row per changed key and none for an unchanged one,
   publishes `site` once, and `GET /site`, the manifest and the test notification's title answer
   the new values with no restart.
5. Each refusal of the Threat model, with a test that fails when the refusing check is removed;
   among them, `UTC` and every name in a fixed copy of Node's
   `Intl.supportedValuesOf('timeZone')` list are accepted, and each zone Refusal 4 names is
   refused. After the switch, `site: {}` changes nothing and writes no audit row. The 418-name
   test loads zones with the system's zone data off the search path
   (`zoneinfo.reset_tzpath(to=[])`), so it fails without the `tzdata` package; the `posix/`
   and `right/` test points the search path at a fixture directory holding
   `posix/Europe/Paris` and `right/Europe/Paris`, so it fails without the prefix check. Both
   call `ZoneInfo.clear_cache()` before and after, since `ZoneInfo` caches by name across the
   test run, and restore the search path with `zoneinfo.reset_tzpath()`. The file's validator
   refuses each zone Refusal 4 names.
6. `dataclasses.fields(Plan)` has no `timezone`, and setup's existing tests pass.
7. The group: the switch with its confirmation; the fields after it; save, refusal, kept edits
   and the announcement; `UTC` first in the list, and selectable and saved after another zone;
   the zone in force offered when the browser's list lacks it. Component tests.
8. e2e: an admin switches the area and renames the site; another user's open page shows the new
   title, and the manifest answers the new name. With a screenshot. The test runs before the
   tests named `_last`, and renames the site back before it ends; the area stays switched for
   the rest of the run, and the tests after it read the name from `GET /site`.
9. `tzdata>=2026.6` is in `app/pyproject.toml`'s dependencies. Docs: CHANGELOG, README (the
   `config/zbui.yaml` row), `config/zbui.example.yaml` (which keeps its `site` section as a
   fresh install's seed), `docs/architecture.md` (the example config), `config/zbui.schema.json`
   (the `Site` field descriptions say the file seeds them until the switch), the plan's S1 and
   S2 rows, `docs/api/openapi.json`, and this spec's Status.

## Out of scope

* Units (S3) and retention (S6), which move with their own switch.
* The stack's `TZ` in `.env`, which sets the containers' clocks for their own logs (D8).
* Showing who last changed the name or zone; the audit log records it.

## Assumptions

* The values live in the `kv` table, one `site` row holding both and a `site.source` row, as
  the features area does. No migration.
* The area is held by the `SiteSettings` service with the site's defaults and branding, behind
  its one lock, rather than a service of its own: one section, one `PATCH`, one lock.
* 100 characters for the name: the manifest's `short_name` is the name too, and a browser
  shortens a long one itself.
* The switch copies the file's values as they are, as the features switch does. The file's
  name is checked for nothing but being a string, as today: the file is the operator's own,
  and its name already reaches the same places. Its zone is checked by Behavior 5's rule, so a
  copied zone is one `PATCH` accepts; the one deployment's `America/Chicago` passes.
* Implemented specs that name `site.name` or `site.timezone` (heater-cycles.md,
  location-panels.md, site-settings.md, config-reload.md) and ADR-0014 describe what was true
  when written; they are not edited.
* An install with the example's `site` section logs Behavior 3's warning at every start after
  the switch until the section is removed, as one with a `features` section does.
* The group sits first in the Site section, since the name is what the section is named for.
