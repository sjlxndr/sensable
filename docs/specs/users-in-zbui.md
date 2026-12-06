# Spec: viewers and operators managed in zbui

Status: draft.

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
  own config file, inline per route, with no include or external data source in its open-source
  edition. The app cannot change that file (D4), so a separate renderer rewrites it and
  Pomerium reloads it in place, as it already does for setup's writes
  ([config-reload.md](config-reload.md)). The app's own check changes at once; the proxy's
  follows within seconds. Removal is therefore immediate (the app refuses every request), and
  an addition can take a few seconds to let the new user past the proxy.
* "No routine change needs a `./zbui` command" against setup writing what the renderer renders
  from. What setup writes for the renderer changes only with bootstrap settings (domain, TLS,
  identity provider) and the file's admins, which stay terminal (C1, D4).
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
   `users.source`. With nothing stored it is `"config"`, and `auth.users` is the list in force,
   as today.
2. **After the switch** the list in force is the file's admins (a user whose `roles` include
   `admin`) followed by the database's users. Each database user has one role, `viewer` or
   `operator`. A file user without `admin` is ignored, with a warning at start naming how many.
   One service holds the list in force in memory, loaded at start and replaced after each
   committed change; `authorize`, the push notifier's allow set (`Notifier.on_alert`) and the
   acknowledger's name rule (`_alert_out`'s count of users) read it instead of `cfg.auth.users`.
   An email is compared lowercased everywhere.

### Switch

3. **Preview.** `GET /users/import` (admin) answers the users the switch would copy: every file
   user without `admin`, with its highest role, and the count of file admins that stay.
   It writes nothing.
4. **Switch.** `POST /users/import` (admin) copies them into the database and sets
   `users.source` to `"database"` in one transaction, audited as `users.import` with the copied
   emails and roles, actor the admin. Once switched it answers 409. Every write in "Changes"
   answers 409 before the switch, naming `POST /users/import`.

### Changes

5. **Add.** `POST /users` (admin) with `email` and `role` (`viewer` or `operator`) adds a user.
   Audited as `user.add` with the role.
6. **Change role.** `PATCH /users/{email}` (admin) with `role` changes a database user's role.
   Audited as `user.update` with the old and new role.
7. **Remove.** `DELETE /users/{email}` (admin) removes a database user. Audited as
   `user.remove` with the role it had. The user's `users` row, preferences and push
   subscriptions are kept, so the notifier's allow set is what stops their notifications, as
   for a user removed from the file today; adding them again restores their preferences.
8. **Effect.** Each change commits, then replaces the list in force, then rewrites the list
   file (Behavior 10), then publishes the `site` event so open pages reload. The next request
   from a removed user is refused by the app with 403.
9. **Read.** `GET /users` (admin) answers `source` and the list in force, each with `email`,
   `role` and, for a database user, who added it and when (`added_by`, `added_at`) and who last
   changed its role and when (`changed_by`, `changed_at`, null when never). Viewers and
   operators get 403.

### The proxy

10. **The list file.** After the switch, the app writes `/data/users/users.json` (host
    `data/app/users/users.json`) at start and after each change: the database's users, each
    an email and a role, written to a temporary file and renamed over the old one. Before the
    switch it writes none, and removes one left there.
11. **What setup writes.** `zbui setup` writes, besides Pomerium's `config.yaml` as today,
    `data/pomerium-base/base.json` (mode 0644): the inputs that `render_pomerium` builds the
    config from, none of them secret (domain, auth domain, identity provider and client id
    and URL, cookie expiry, TLS mode and ACME email, the Zigbee2MQTT route), and the file's
    users with their roles. It creates `data/app/users/` owned by the setup user, so Docker
    does not create it as root. `config.yaml` is built from these by one function, called by
    setup with the file's users and by the renderer with the list in force.
12. **The renderer.** A new compose service, `pomerium-render`, runs the app image's
    `zbui render-pomerium`, hardened like the app, with no network. It mounts
    `data/pomerium-base` and `data/app/users` read-only, and `data/pomerium` read-write; the
    app mounts nothing of Pomerium's. Every 2 seconds it reads the list file. When the list's
    content has changed since its last render, and at its own start, it renders: with no list
    file, the base's users, which is what setup wrote; with one, the base's admins followed by
    the listed users. Every user, admin or not, goes in the routes' `allow` policy; only the
    base's admins go in the Zigbee2MQTT route's `admins` policy, so nothing the list says can
    reach it. It writes `config.yaml` by rename only when the result differs from the file.
    It refuses (Threat model) what is not a list of users, and logs each render.
13. **Without Pomerium.** With another verifier (`ZBUI_AUTH_VERIFIER` other than `pomerium`), the list in
    force feeds only the app's check, as `auth.users` does today; the renderer has nothing to
    write and exits after logging so, and compose does not restart it.

### The Admin page

14. **Users section.** A "Users" section on the Admin page. Before the switch it offers
    "Manage users in zbui", which shows the preview (Behavior 3) and asks for confirmation.
    After it, the section lists the users in force: each user's email and role; for a viewer
    or operator, "Added by {email}, {date}" and, when changed, "Changed by {email}, {date}",
    a role list (Viewer, Operator) and a Remove button; for an admin, no controls, and one line
    under the list: "Admins are added on the host."
15. **Confirmed first.** A change that widens what others can do opens a dialog that names the
    user and what the role lets them do, and is sent only on confirm: adding a user ("{email}
    will be able to sign in and see every device and alert.", plus "and control devices when
    device control is on" for an operator), and raising a viewer to operator. Removing a user
    asks for confirmation as other removals do. Lowering an operator to viewer is sent at once.
16. **Add form.** An email field and a role list (Viewer by default) with an "Add user" button.
    A refusal is announced as other Admin forms announce theirs, and focus returns to the
    field it names.

## Threat model

**What crosses the boundary:** emails and roles from signed-in admins' browsers, through the
database and the list file, into Pomerium's policy. Whoever holds an admin session controls
them. The list file is written by the app, so a compromised app process controls it too.

**Accepted:** a stolen admin session can add viewers and operators, and remove them (D4). It
is shown to every admin in the list with who and when, and audited. A compromised app can let
any email past the proxy as a non-admin, which it can already do by answering requests itself.

**Refused:**

1. Every route in "Switch" and "Changes", and `GET /users`, by a viewer or operator: 403,
   nothing written.
2. A role other than `viewer` or `operator`, `admin` included: 422, nothing written.
3. An email that is not a valid address (the file's own `EmailStr` check), is over 254
   characters, or holds whitespace or a control character: 422, nothing written.
4. An email already in force, compared lowercased, a file admin included: 409, nothing written.
5. Changing or removing a file admin: 409; an email not in force: 404; nothing written.
6. Any change before the switch, and the switch after it: 409, nothing written.
7. A write without the CSRF header: refused as every write is today.
8. The renderer, given a list file that does not parse, is not a list of users, or holds more
   than 1000 entries, leaves `config.yaml` as it is and logs why. An entry whose email is not
   valid by the same check as item 3, or whose role is not `viewer` or `operator`, is left out
   and logged, and the rest are rendered. A listed email never reaches the `admins` policy.
   The renderer writes nothing but `data/pomerium/config.yaml`.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Behaviors 1 to 16, done when the acceptance criteria pass.

## Acceptance criteria

1. Before the switch the list in force is `auth.users`, `users_source` is `"config"`, and no
   list file exists. Tests in `app/tests/test_users.py`.
2. The preview lists the file's non-admins with their highest role and the admin count, and
   writes nothing; the switch copies them, sets the source, audits `users.import`, and answers
   409 the second time; a file non-admin is ignored after it, with the warning at start.
3. Add, change role and remove each commit, audit, replace the list in force, rewrite the list
   file and publish `site`; a removed user's next request gets 403; an added user's next
   request is admitted; push delivery skips a removed user and reaches an added one; the
   acknowledger's name follows the count in force.
4. Each refusal 1 to 7 of the Threat model, with nothing written; each refusal test fails with
   its check removed.
5. `GET /users` answers the list with who and when, and 403 for a viewer and an operator.
6. The renderer (unit tests on the render function and its loop, against temporary
   directories): with no list file it renders exactly what setup renders; with a list it
   renders the base's admins and the listed users in `allow` and only the base's admins in
   `admins`; refusal 8's cases each leave the file or drop the entry as stated; an unchanged
   list writes nothing; another verifier exits.
7. Setup writes `base.json` with no secret in it (checked against the generated secrets'
   values) and creates `data/app/users/`.
8. The web: the Users section before and after the switch, the confirmations of Behavior 15
   and which changes skip them, the Add form's refusal and focus, and no controls on an admin.
   Component tests.
9. e2e: an admin adds `newviewer@example.com` as a viewer after confirming; that user then
   signs in through Pomerium (within the renderer's and Pomerium's reload, waited for) and sees
   the dashboard but not the Admin page; the admin removes them, and their next page load is
   refused.
10. Docs: an ADR for the renderer, D4's row in the plan, CHANGELOG, README's config row,
    docs/architecture.md (the new service and who writes Pomerium's config),
    `config/zbui.example.yaml`'s `auth.users` comment, AGENTS.md's layout row for
    `compose.yaml`, `config/zbui.schema.json` if it changes, `docs/api/openapi.json`, and this
    spec's Status.

## Out of scope

* Granting or removing the admin role in the UI (D4, C9).
* Telling other admins of a change by push notification; the list shows it (issue #58 covers
  push to admins for pairing).
* Deleting a removed user's preferences or push subscriptions.
* Users and roles with a verifier other than Pomerium beyond the app's own check.
* Groups, invitations and expiring access.

## Deferred

None.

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
  separate from `users`, whose rows are created on first sign-in.
