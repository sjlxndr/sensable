---
status: accepted
date: 2026-12-05
---

# Pomerium's config is rendered by a container of its own

Carries out decision D4 of [the configurability plan](../plans/configurability.md), "the app
updates Pomerium's allowlist", for [docs/specs/users-in-zbui.md](../specs/users-in-zbui.md).

## Audience

Whoever changes how Pomerium's config is written, or what the app may write, and operators
reading `compose.yaml` who find a `pomerium-render` service and want to know why it exists.

## Context and Problem Statement

Once viewers and operators are managed in zbui, the list in the database has to reach
Pomerium's policy, which Pomerium reads only from its own config file, inline per route. Its
open-source edition describes no include and no external policy source (its policy and PPL
reference pages, read 2026-12-05). Setup wrote that file from `.env` and `config/zbui.yaml`,
and Pomerium reloads it in place when it changes ([config-reload.md](../specs/config-reload.md)).
The app holds an admin's session, so whatever the app can write, a stolen admin session can
write too. That file also holds the identity provider, the TLS settings and the routes, which
D4 and C1 keep out of the UI.

## Decision Drivers

* A stolen admin session must not change Pomerium's identity provider, TLS or routes.
* A change to the list takes effect without a restart.
* Setup and the renderer must not undo each other's writes.
* No secret leaves `secrets/` for this.

## Considered Options

1. **A renderer container.** The app writes only the list of users and roles. A separate
   service with no network reads that list and a base setup writes (the non-secret inputs and
   the file's admins) and renders the config; setup renders it with the same function.
2. **The app writes the config.** The app mounts `data/pomerium` and renders the file itself.
3. **Only the app checks the list.** Pomerium lets any account its identity provider signs in
   through, and the app refuses everyone not on the list.

## Decision Outcome

Option 1, chosen by the owner on 2026-12-05.

Option 2 gives the app, and so a stolen admin session or a compromised app process, write
access to the file that names the identity provider and the routes. Option 3 lets every account
of a public identity provider past the proxy to the app, where only the app's own check stops
it, giving up the proxy's half of the defense in depth in
[ADR-0005](0005-auth-pomerium-pluggable-idp.md).

### Consequences

* Good: the app writes one file, `data/app/users/users.json`, holding emails and roles. The
  renderer leaves out any entry that is not a viewer or operator with a valid address, and
  takes admins only from setup's base, so nothing the app writes reaches the Zigbee2MQTT route
  or grants admin.
* Good: the renderer and setup build the file with one function, `config_text` in
  `app/src/zbui/pomerium.py`, and each writes only when the result differs, so `./zbui up`
  after a change in zbui leaves Pomerium's config as the renderer wrote it.
* Bad: one more service in the stack. It polls every 2 seconds, so an added user can wait a few
  seconds at the proxy; a removed user is refused by the app at once.
* Bad: the renderer's state is visible only in its log for now; showing it in the UI is
  deferred to item O2 of the plan.
