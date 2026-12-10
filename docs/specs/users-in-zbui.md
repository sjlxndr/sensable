# Spec: viewers and operators managed in zbui

Status: implemented (PR #177).

Amended by [transports.md](transports.md), phase 2c: the renderer's base holds `routes`, each
enabled transport's admin-only routes, in place of the Zigbee2MQTT route's `z2m_route` and
`z2m_domain`.

**Audience:** whoever implements or reviews item S4 of
[the configurability plan](../plans/configurability.md) (decision D4), and whoever later
touches who may sign in. It says what an admin can change about other users, how the change
reaches the proxy without the app writing the proxy's config, what is refused, and what the
other admins see.

**Where the constraints conflict:**

* "The file only seeds a fresh install" against D4's "admins stay in `config/zbui.yaml`". Admins
  are the one part of an area that stays in the file for good, so granting admin keeps needing
  host access (C9). The switch moves viewers and operators only.
* "A change takes effect without a restart" against Pomerium reading its policy only from its
  own config file, inline per route: its documentation describes no include and no external
  data source outside its Enterprise edition (pomerium.com/docs/reference/routes/policy and
  /docs/internals/ppl, read 2026-12-05). The app cannot change that file (D4), so a separate
  renderer rewrites it and Pomerium reloads it in place, as it already does for setup's writes
  ([config-reload.md](config-reload.md), which shows route, IdP and certificate changes; a
  policy-only change is first shown by this spec's e2e). The app's own check changes at once;
  the proxy's follows within seconds. Removal is therefore immediate at the app (Behavior 8),
  and an addition can take a few seconds to let the new user past the proxy.
* "No routine change needs a `./zbui` command" against setup writing what the renderer renders
  from. What setup writes for the renderer changes only with bootstrap settings (domain, TLS,
  identity provider) and the file's admins, which stay terminal (C1, D4). Setup still writes
  Pomerium's config, so it renders the same thing the renderer does (Behavior 11).
* The LAN-only verifier treats every request as an admin (`trusted_roles` in `authorize`,
  ADR-0005), so there a list of viewers grants nothing. The area does not apply under it
  (Behavior 13).
* "The UI shows controls, not explanations" against admins appearing in the list with no
  controls. The list shows them with their role and no buttons, and one line saying admins are
  added on the host, which is where they are set now rather than where they used to be.

## Problem

`auth.users` in `config/zbui.yaml` is the allowlist: `authorize` in
`app/src/zbui/auth/__init__.py` checks it on every request, and `render_pomerium` in
`app/src/zbui/setup.py` writes it into each protected route of `data/pomerium/config.yaml`.
Letting a family member see the dashboard, or making someone an operator, means editing the
file, running `./zbui setup` and `./zbui up`.

## Behavior

### Who is in force

1. **Source.** `GET /site` gains `users_source`: `"config"` or `"database"`, from the kv row
   `users.source`, or null under the LAN-only verifier (Behavior 13). With nothing stored it is
   `"config"`, and `auth.users` is the list in force, as today.
2. **After the switch** the list in force is the file's admins (a user whose `roles` include
   `admin`) followed by the database's users. Each database user has one role, `viewer` or
   `operator`. A file user without `admin` is ignored, with a warning at start naming how many. One
   service holds the list in force in memory, loaded at start and replaced after each committed
   change; `authorize`, the push notifier's allow set (`Notifier.on_alert`) and the acknowledger's
   name rule (`_alert_out`'s count of users) read it instead of `cfg.auth.users`. An email is
   compared lowercased everywhere.

### Switch

3. **Preview.** `GET /users/import` (admin) answers the users the switch would copy: every file user
   without `admin`, with its highest role, and the count of file admins that stay. It writes
   nothing.
4. **Switch.** `POST /users/import` (admin) copies them into the database and sets `users.source` to
   `"database"` in one transaction, audited as `users.import` with the copied emails and roles,
   actor the admin. When the file holds more than 1000 users without `admin` it answers 409 and
   copies none (Behavior 5's limit). Once switched it answers 409. Every write in "Changes" answers
   409 before the switch, naming `POST /users/import`. The switch and every change run under one
   lock, as `Features` serializes its writes.

### Changes

5. **Add.** `POST /users` (admin) with `email` and `role` (`viewer` or `operator`) adds a user,
   stored lowercased. Audited as `user.add` with the role. At 1000 database users it answers 409,
   the renderer's limit (Threat model, item 8).
6. **Change role.** `PATCH /users?email={address}` (admin) with `role` changes a database user's
   role. Audited as `user.update` with the old and new role. The address is a percent-encoded query
   parameter, not a path segment, so an address holding `/` reaches the app unchanged through the
   proxy, which may normalize an escaped `/` in a path.
7. **Remove.** `DELETE /users?email={address}` (admin), addressed as in Behavior 6, removes a
   database user. Audited as `user.remove` with the role it had. The user's `users` row, preferences
   and push subscriptions are kept, so the notifier's allow set is what stops their notifications,
   as for a user removed from the file today; adding them again restores their preferences.
8. **Effect.** Each change commits, then replaces the list in force, then rewrites the list file
   (Behavior 10), then publishes the `site` event so open pages reload. The next request from a
   removed user is refused by the app with 403, and an open event stream (`GET /events`) checks its
   user against the list in force before each event and keepalive and ends once they are not in it;
   an identity the verifier trusts as admin without the list (LAN-only) is not checked. If the list
   file cannot be written, the change stays committed and in force at the app, the `site` event is
   still published, the request answers 503 naming the failure, and the file is written again at the
   next change and at start; until a write succeeds `GET /users` answers `list_written: false`, and
   the Users section shows "Sign-in proxy not updated: {reason}."
9. **Read.** `GET /users` (admin) answers `source`, `list_written` and the list in force, each with
   `email`, `role` and, for a database user, who added it and when (`added_by`, `added_at`) and who
   last changed its role and when (`changed_by`, `changed_at`, null when never). Viewers and
   operators get 403.

### The proxy

10. **The list file.** After the switch, the app writes `/data/users/users.json` (host
    `data/app/users/users.json`) at start and after each change: `{"users": [{"email": "...",
    "role": "viewer" | "operator"}, ...]}`, the database's users, written to a temporary file in
    that directory and renamed over the old one. Before the switch it writes none, and removes one
    left there.
11. **What setup writes.** `zbui setup` writes `data/pomerium-base/base.json` (mode 0644): the
    verifier, and for Pomerium the inputs its config is built from, none of them secret (domain,
    auth domain, identity provider and client id and URL, cookie expiry, TLS mode and ACME email,
    the Zigbee2MQTT route), and the file's users with their roles. It creates `data/app/users/` and
    `data/pomerium-base/` owned by the setup user, so Docker does not create them as root.
    `config.yaml` is built by one function that takes the base and the list file, if there is one,
    and no secret, under one header for both writers: "# Generated by zbui from .env,
    config/zbui.yaml and the users set in zbui. Do not edit."; `render_pomerium` keeps writing
    `secrets/pomerium.env` and creating `autocert/`, and calls that function for `config.yaml`, so
    setup and the renderer write the same file and `./zbui up` after the switch does not drop the
    database's users.
12. **The renderer.** A new compose service, `pomerium-render`, runs the app image's `zbui
    render-pomerium`, hardened like the app, with no network. It mounts `data/pomerium-base` and
    `data/app/users` read-only, and `data/pomerium` read-write; the app mounts nothing of
    Pomerium's. Every 2 seconds it reads the base and the list file and renders: with no list file,
    the base's users, which is what setup writes before the switch; with one, the base's admins
    followed by the listed users. Every user, admin or not, goes in the routes' `allow` policy; only
    the base's admins go in the Zigbee2MQTT route's `admins` policy, so nothing the list says can
    reach it. When the result differs from `config.yaml` (a change to the list, or setup having
    written the file), it writes it through a temporary file in `data/pomerium` renamed over it, and
    logs the render. Setup and the renderer each name their temporary file uniquely per write, so a
    render during `./zbui up` cannot take setup's file from under it. A missing or unreadable
    `base.json` leaves `config.yaml` as it is, logged, and the next poll tries again. It refuses
    (Threat model) what is not a list of users.
13. **Without Pomerium.** The renderer reads the verifier from `base.json`; with any other
    (`ZBUI_AUTH_VERIFIER` other than `pomerium`) it has nothing to write and exits 0 after logging
    so. Its restart policy is `on-failure`, so a clean exit stays exited, where the other services'
    `unless-stopped` would restart it. Under the JWT-header verifier the list in force feeds the
    app's check, as `auth.users` does today. Under the LAN-only verifier it grants nothing, so
    `users_source` is null, the Users section is not shown, and every route in "Switch" and
    "Changes" answers 409 saying users are not checked under the LAN-only verifier.

### The Admin page

14. **Users section.** A "Users" section on the Admin page, shown when `users_source` is not null.
    Before the switch it offers "Manage users in zbui", which shows the preview (Behavior 3) and
    asks for confirmation. After it, the section lists the users in force: each user's email and
    role; for a viewer or operator, "Added by {email}, {date}" and, when changed, "Changed by
    {email}, {date}", a role list (Viewer, Operator) and a Remove button; for an admin, no controls,
    and one line under the list: "Admins are added on the host."
15. **Confirmed first.** A change that widens what others can do opens a dialog that names the user
    and what the role lets them do, and is sent only on confirm: adding a user ("{email} will be
    able to sign in and see every device and alert.", plus "and control devices when device control
    is on" for an operator), and raising a viewer to operator. Removing a user asks for confirmation
    as other removals do. Lowering an operator to viewer is sent at once.
16. **Add form.** An email field and a role list (Viewer by default) with an "Add user" button. A
    refusal is announced as other Admin forms announce theirs, and focus returns to the field it
    names.

## Threat model

**What crosses the boundary:** emails and roles from signed-in admins' browsers, through the
database and the list file, into Pomerium's policy. Whoever holds an admin session controls
them. The list file is written by the app, so a compromised app process controls it too.

**Accepted:**

* A stolen admin session can add viewers and operators, and remove them (D4). It is shown to
  every admin in the list with who and when, and audited.
* A compromised app can let any email past the proxy as a non-admin, which it can already do by
  answering requests itself.
* The renderer can write all of `data/pomerium`, `autocert/` included. It is the app image's
  own code, with no network and nothing to read but the base and the list.
* Restoring a database restores its users and its switch; losing it returns the list in force,
  at the app and at the proxy, to the file's users. Restore is a terminal recovery step.
* Losing the list file after the switch makes the renderer admit the file's users without
  `admin` at the proxy until the app's next start or change writes it again; the app still
  refuses whoever is not in force.

**Refused:**

1. Every route in "Switch" and "Changes", and `GET /users`, by a viewer or operator: 403, nothing
   written.
2. A role other than `viewer` or `operator`, `admin` included: 422, nothing written.
3. An email that holds whitespace or a control character, is over 254 characters, is not a valid
   address by the file's own `EmailStr` check, or that the check would rewrite other than in letter
   case (a display-name form such as `Name <a@example.com>`; the raw input lowercased is compared
   with the check's result lowercased): 422, nothing written.
4. An email already in force, compared lowercased, a file admin included: 409, nothing written; two
   adds of one email at once give one 201 and one 409. A 1001st database user, and a switch that
   would copy more than 1000: 409.
5. Changing or removing a file admin: 409; an email not in force: 404; nothing written.
6. Any change before the switch, the switch after it, and either under the LAN-only verifier: 409,
   nothing written.
7. A write without the CSRF header: refused as every write is today.
8. The renderer, given a list file that does not parse, is not an object whose `users` is a list of
   objects with `email` and `role`, or holds more than 1000 entries, leaves `config.yaml` as it is
   and logs why. An entry whose email is not valid by the same check as item 3, or whose role is not
   `viewer` or `operator`, is left out and logged, and the rest are rendered. A listed email never
   reaches the `admins` policy. The renderer writes nothing but `data/pomerium/config.yaml` and its
   temporary file.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Behaviors 1 to 16, done when the acceptance criteria pass.

## Acceptance criteria

1. Before the switch the list in force is `auth.users`, `users_source` is `"config"`, and no list
   file exists (one left there is removed at start). Tests in `app/tests/test_users.py`, which joins
   the TimescaleDB list in `.github/local-suite` and AGENTS.md; the migration adding `user_roles` is
   tested in `app/tests/test_migrations.py`.
2. The preview lists the file's non-admins with their highest role and the admin count, and writes
   nothing; the switch copies them, sets the source, audits `users.import`, and answers 409 the
   second time; a file non-admin is ignored after it, with the warning at start.
3. Add, change role and remove each commit, audit, replace the list in force, rewrite the list file
   and publish `site`; a removed user's next request gets 403 and their open event stream ends; an
   added user's next request is admitted; push delivery skips a removed user and reaches an added
   one; a user removed and added again has their preferences; the acknowledger's name follows the
   count in force; an address holding `/` is changed and removed through the query parameter; a
   list-file write that fails answers 503, leaves the change in force, sets `list_written` false,
   and is written at the next change.
4. Each refusal 1 to 7 of the Threat model, with nothing written; each refusal test fails with its
   check removed. Under the LAN-only verifier `users_source` is null.
5. `GET /users` answers the list with who and when, and 403 for a viewer and an operator.
6. The renderer (unit tests on the render function and its loop, against temporary directories):
   with no list file it renders exactly what setup renders; with a list it renders the base's admins
   and the listed users in `allow` and only the base's admins in `admins`; refusal 8's cases each
   leave the file or drop the entry as stated; an unchanged result writes nothing; a `config.yaml`
   overwritten with other content is rendered again at the next poll; a missing `base.json` writes
   nothing; another verifier exits 0; the temporary file's name differs between two writes; and the
   renderer's directory listing after a render holds only `config.yaml` beside what was there.
7. Setup writes `base.json` with no secret in it (checked against the generated secrets' values),
   creates `data/app/users/` and `data/pomerium-base/`, and, given a list file, writes the same
   `config.yaml`, header included, that the renderer does.
8. The web: the Users section before and after the switch, the confirmations of Behavior 15 and
   which changes skip them, the Add form's refusal and focus, and no controls on an admin. Component
   tests.
9. e2e (`tests/e2e/run.sh` and `tests/e2e/proxy.sh` start `pomerium-render` with the rest): an admin
   switches users into zbui, then adds `newviewer@example.com` as a viewer after confirming; that
   user then signs in through Pomerium (within the renderer's and Pomerium's reload, waited for) and
   sees the dashboard but not the Admin page; the admin removes them, and their next page load is
   refused.
10. Docs: an ADR for the renderer, D4's entry in the plan, CHANGELOG, README's config row,
    docs/architecture.md (the new service and who writes Pomerium's config),
    `config/zbui.example.yaml`'s `auth.users` comment, AGENTS.md's layout row for `compose.yaml`,
    `config/zbui.schema.json` if it changes, `docs/api/openapi.json`, and this spec's Status.

## Out of scope

* Granting or removing the admin role in the UI (D4, C9).
* Telling other admins of a change by push notification; the list shows it (issue #58 covers
  push to admins for pairing).
* Deleting a removed user's preferences or push subscriptions.
* Users and roles with a verifier other than Pomerium beyond the app's own check.
* Groups, invitations and expiring access.

## Deferred

* Showing the renderer's own state (last render, refusals) in the UI: plan item O2 (read-only
  status and logs in Admin) covers it. Until then its log is the record.

## Assumptions

* One role per database user: the file allows several (`roles: list[Role]`), but only the
  highest matters (`top_role`), so the switch copies that one.
* The list in force puts the file's admins first; an email both a file admin and in the
  database cannot arise from the API (refusal 4), and if the file later makes a database user
  an admin, the admin role wins and the database row is shown with no controls until removed
  from the file.
* The renderer polls every 2 seconds rather than watching for file events, which bind mounts
  and rename-over writes make unreliable; that puts an addition through the proxy in about
  2 seconds plus Pomerium's own reload.
* The list file lives under the app's existing `data/app` volume, so the app gains no mount.
* The new table is `user_roles` (email, role, added_by, added_at, changed_by, changed_at),
  separate from `users`, whose rows are created on first sign-in; its migration takes the next
  number on `main` when this merges.
* After the file's admins, the users added in zbui are listed, and written to the list file, by
  email.
* "Sign-in proxy not updated: {reason}" takes its reason from the 503's detail when the failure
  happens in the open page; `GET /users` carries no reason, so a page loaded afterwards says the
  last change could not be written and the next change tries again.
* The API and the renderer check an address with one function, `email_address` in
  `app/src/zbui/text.py`.
* `pomerium-render` is healthy while Pomerium's config is what it would render now (`zbui
  render-pomerium --check`), in place of the image's check of the web app it does not run.
