# Spec: admins turn device control, pairing and metrics on and off in the UI

Status: implemented (PR #155).

Amended by [firmware-updates.md](firmware-updates.md): a fourth feature, `firmware`, which a stored
value or import audit entry without it reads as off.

**Audience:** whoever implements or reviews item S7 of
[the configurability plan](../plans/configurability.md), with metrics (decisions D5 and D8),
and later whoever adds a site-wide on/off setting. It says which settings move, how they move,
what the API refuses, and what an admin sees.

## Problem

Three app-level settings turn a capability on or off, and only the terminal can change them:

1. `features.control` in `config/zbui.yaml` (`Features` in `app/src/zbui/config.py`): operators
   may send commands to writable devices. Read by `command` in `app/src/zbui/api/routes.py`
   (`s.cfg.features.control`) and shown to the UI in `GET /site`.
2. `features.pairing`: admins may open permit join and remove devices. Read by
   `require_pairing` in the same file, and shown in `GET /site`.
3. `ZBUI_METRICS_ENABLED` in `.env` (`Settings.metrics_enabled`): Prometheus metrics at
   `/metrics`. `create_app` in `app/src/zbui/api/app.py` registers the route only when it is on.

Each takes a file edit and `./zbui up`. The owner wants every app-level switch in the UI
(D8). The built-in alerts' switches go with the alerts area (plan step 3), and the API docs page
and the stack's switches stay in `.env` (D8).

## Behavior

1. **The `features` area.** Control, pairing and metrics are one area with one one-way switch
   from the file to zbui's database, as ADR-0018 decided for each area. Until the switch,
   control and pairing come from `config/zbui.yaml` and metrics from `.env`, as today. After it,
   the database sets all three and neither file does.
2. **The switch.** `GET /api/v1/features/import` answers what the switch would copy:
   `{"control": bool, "pairing": bool, "metrics": bool}`, the values in force now. It writes
   nothing. `POST /api/v1/features/import` stores those values and marks the area switched in
   one transaction, writes one audit row (`features.import`, the copied values as detail), tells
   open pages to reload the site (the `site` event), and answers the copied values. Both answer
   409 once the area is switched.
3. **After the switch the file is ignored.** At start, the app logs a warning when
   `config/zbui.yaml` holds a `features` section or the environment sets
   `ZBUI_METRICS_ENABLED` (`model_fields_set` on `SiteConfig` and `Settings`), naming what it
   ignores. Neither default alone warns.
4. **Reading.** `GET /api/v1/features` answers, for admins:

   | Key | Value |
   |---|---|
   | `source` | `"config"` before the switch, `"database"` after |
   | `control`, `pairing`, `metrics` | the value in force |
   | `changed` | per key, the latest audit row that set it (`by`, the admin's email; `at`; `value`); null before the switch |

   The switch counts as a change of all three, so after it no key's `changed` is null.
   `GET /api/v1/site` keeps its `features` object (`control`, `pairing`, `push`) for every
   role, and gains `features_source`.
5. **Changing.** `PATCH /api/v1/features` takes any of `control`, `pairing` and `metrics`, each
   a JSON boolean (`StrictBool`, other keys forbidden), and stores them. A key whose value
   changes writes one audit row (`features.update`, the key as target, `{"value": bool}` as
   detail); a key sent with its current value writes none, and an empty body changes nothing.
   The values and their audit rows are written in one transaction, so a failed write stores
   neither. The change applies to the next request on every route, and the app sends the `site`
   event. It answers as `GET /features` does. The body is validated before the switch is
   checked, so an invalid body answers 422 even before the switch.
6. **One write at a time.** The switch and `PATCH` take one lock, so two concurrent `PATCH`
   requests on different keys both apply, and of two concurrent switches one answers 409.
7. **Effects.** With control off, `POST /devices/{device_id}/commands` answers 403; with
   pairing off, the pairing routes answer 403, as today. `/metrics` is always registered and
   reads the value in force on each request: off, it answers a 404 problem response, as an
   unknown path does; on, 200 with the Prometheus text. zbui checks no role for `/metrics`, as
   today; in the default stack the proxy admits only listed users to it.
8. **The UI.** A Features section on the Admin page, after Device settings.
   * Before the switch, it says the three settings come from `config/zbui.yaml` and `.env`, and
     offers "Manage features in zbui". That opens a confirmation listing the values to be
     copied and saying the switch is one-way.
   * After it, one checkbox each: Device control ("operators can switch writable devices and change their settings"),
     Pairing ("admins can pair and remove devices"), Metrics ("Prometheus metrics at
     /metrics, with no role check"). Under each, who last changed it and when.
   * Turning control or pairing on asks for confirmation, naming what it allows; turning
     anything off, or metrics on, does not.
   * A save is not shown as done until the server accepts it. On failure the checkbox shows
     the stored value again and the section says "Not saved: " and the reason.
   * Every open Admin page reloads the section on the `site` event, so another admin sees a
     change, and who made it, without reloading.

## Threat model

**What crosses the boundary:** requests from signed-in users' browsers to the four new routes
and to `PATCH /features` in particular. Whoever holds a session controls them, including someone
with a stolen admin session. `config/zbui.yaml` and `.env` are the operator's own, not a
boundary.

**Accepted (D5):** an admin session can turn on device control and pairing, which before this
change took host access (ADR-0010, ADR-0015), and metrics, which publishes process and ingest
counters with no role check. What limits it: the action is audited, and every admin sees who
turned it on and when (Behavior 4 and 8).

**Refused:**

1. A request from a viewer or operator to any of the four routes: 403, nothing written. A
   request with no verified identity is refused 401 by the existing verifier, as on every route.
2. `PATCH /features` before the switch, and `POST /features/import` after it: 409, nothing
   written.
3. A `PATCH /features` body with a value that is not a JSON boolean (`"true"`, `1`, `null`) or
   with a key other than the three: 422, nothing written.
4. `PATCH /features` or `POST /features/import` failing the existing CSRF check (an
   `X-Requested-With` header other than `zbui`, or an `Origin` other than zbui's): 403, nothing
   written.
5. `/metrics` while metrics is off: 404, whatever the source.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so the repository has no scanning finding to file.

## Acceptance criteria

Criteria 1 to 8 are tests that fail before the change.

1. Before the switch, `GET /features` and `GET /features/import` answer the file's control and
   pairing and the environment's metrics, and `GET /site` answers `features_source: "config"`.
2. `POST /features/import` stores the values, writes one `features.import` audit row, sends the
   `site` event, and from then `GET /features` answers `source: "database"` with those values;
   a second `POST` answers 409.
3. After the switch, a changed `config/zbui.yaml` or `.env` value no longer changes the values
   in force across a restart, and the app logs the warning of Behavior 3.
4. `PATCH /features` changes each key, writes one audit row per changed key and none for an
   unchanged one, sends the `site` event, and `GET /features` answers the latest change per key
   with its admin and time.
5. With control turned off and on through `PATCH`, the command route answers 403 and then
   accepts the command; likewise the permit-join route for pairing; likewise `/metrics` 404 and
   200 for metrics. Each without a restart.
6. Each refusal of the Threat model, with a test that fails when the refusing check is removed.
7. Two concurrent `PATCH` requests on different keys both apply, with one audit row each; of
   two concurrent switches, one answers 409 and one audit row is written. A failed audit write
   leaves the stored values unchanged.
8. The Features section: the switch and its confirmation; a checkbox per setting with its last
   change; the confirmation when turning control or pairing on, and none when turning either
   off; "Not saved" with the stored value restored when the save fails; a reload on the `site`
   event. Component tests in vitest.
9. `docs/api/openapi.json` is regenerated, with the `/events` description naming features
   among the `site` event's causes. `config/zbui.example.yaml`, `.env.example`, `README.md`,
   `docs/architecture.md`, `docs/hardware-day.md` and `CHANGELOG.md` say the file sets these
   only until the switch.
10. The running app shows the section working in a browser: switch, turn control on, see the
   command route accept, turn it off.

## Out of scope

* The built-in alerts' on/off settings (`offline`, `stale_after`, `battery_low` in
  `alerts.defaults`): they move with the alerts area's own switch, plan step 3 (D8).
* The API docs page and the stack's switches in `.env` (D8).
* The Site settings page (D2, plan step 4). The section sits on the Admin page until that page
  exists.
* A notification to the other admins when a feature is turned on. The last-change line is what
  D5 asks for.

## Deferred

* Done: turning pairing off now also closes a permit-join window already open
  ([pairing-off-closes-window.md](pairing-off-closes-window.md),
  [#156](https://github.com/sjlxndr/zbui/issues/156)).

## Assumptions

* The values live in the existing `kv` table: one `features` row holding the three values and a
  `features.source` row for the switch, like `locations.source`. No migration.
* Metrics joins the `features` area rather than taking a switch of its own, so one switch moves
  every app-level on/off setting that has a source today.
* The section goes on the Admin page, not a new Site settings page; moving it there in step 4
  is a component move.
* Saves are confirmed by the server before the checkbox shows them, unlike the per-user
  preferences, because these settings change what other users can do.
* `changed` comes from the audit log rather than a column of its own; with the values and the
  audit rows in one transaction, the record and the display cannot disagree.
* Before the switch the values come from `SiteConfig` and `Settings` exactly as today, so the
  existing tests that set them through `site_config(features=...)` and `metrics_enabled` stay
  valid unchanged.
