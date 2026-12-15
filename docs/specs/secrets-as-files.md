<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the database password and Pomerium's secrets reach their containers as files

Status: implemented (PR #322) (issue #296)

Follows [hardening-items.md](hardening-items.md), which moved the Cloudflare tunnel token to a
file for the same reason and filed this as its Deferred item.

Amended by [jwt-header-pomerium.md](jwt-header-pomerium.md): under `jwt-header`, Pomerium now runs
with a config of public routes, so the shared and cookie secrets are generated as under the other
verifiers, and the IdP client secret file stays empty. That supersedes Behavior 3's `jwt-header`
bullet, criterion 3's sentence on a fresh `jwt-header` root, the hazard in "An empty file must not
stand in for a generated secret" (setup no longer writes those two files empty), and the Out of
scope item on what Pomerium does under `jwt-header`.

## Requirement

Issue [#296](https://github.com/sjlxndr/sensable/issues/296): secrets that reach a container
through `env_file` show in `docker inspect` and `docker compose config`. Each of these reaches its
consumer as a file instead, and `docker inspect` on the running containers shows none of them:

* the Postgres password inside `SENSABLE_DATABASE_URL` in `data/app.env`;
* the IdP client secret and Pomerium's shared and cookie secrets in `secrets/pomerium.env`.

## Audience

The owner, who runs the only deployment and upgrades it with `./sensable standup` and `cutover`;
whoever builds it; the gate reviewer.

Conflicts among the stated constraints, and how this spec settles each:

* **Rollback needs the previous image to read the new layout.** Both colors share
  `data/app.env` and the `x-app` anchor in `compose.yaml`, so after an upgrade a `cutover` back
  (ADR-0032) runs the previous image with the new `app.env`. A setting only the new image reads,
  such as a `SENSABLE_DATABASE_PASSWORD_FILE`, would leave the previous image with a URL that has
  no password. The password goes in a PostgreSQL password file named by `PGPASSFILE` instead:
  asyncpg, which every image so far connects through, reads that file when the URL carries no
  password. No app code changes.
* **`up -d` does not see a secret file's content.** With the secrets out of
  `secrets/pomerium.env`, a new IdP client secret in `.env` would no longer recreate Pomerium.
  Pomerium keeps an `env_file` that holds only a hash of its secret files, as cloudflared does
  (`render_cloudflared` in `app/src/sensable/setup.py`).
* **Compose requires every declared secret file to exist** when it creates containers, in every
  mode, including those where the service never starts. Setup writes each new file in every
  mode, empty where it is unused, as `render_app` already does for `mqtt_simulator.txt` and
  `postgres_password.txt`.
* **An empty file must not stand in for a generated secret.** `_b64secret` today returns
  whatever an existing file holds, so an empty file written under `jwt-header` would leave
  Pomerium, after a switch to `pomerium` or `lan-only`, with empty shared and cookie secrets,
  which the pinned image accepts without complaint. Setup generates a value when the file is
  missing or empty, as `secret` already does.
* **The mock IdP does not check the client secret**, so an e2e sign-in passes whether or not
  Pomerium read its IdP client secret file. The mock refuses a token request with the wrong
  secret, as a real IdP does, so the sign-in shows the file was read.

## Current behavior

* `render_app` in `app/src/sensable/setup.py` writes, under the `timescale` profile,
  `SENSABLE_DATABASE_URL=postgresql+asyncpg://<user>:<password>@timescale:5432/<db>` to
  `data/app.env`, which `app-blue` and `app-green` read through `env_file` (the `x-app` anchor).
  The password is `secrets/postgres_password.txt`, generated once by `secret` and never
  overwritten; the `timescale` service reads it through `POSTGRES_PASSWORD_FILE`.
* `render_pomerium` writes `secrets/pomerium.env` with `SHARED_SECRET`, `COOKIE_SECRET` and
  `IDP_CLIENT_SECRET` (empty unless the verifier is `pomerium`), which the `pomerium` service
  reads through `env_file`. It runs only under the `pomerium` and `lan-only` verifiers. The shared
  and cookie secrets are generated once into `secrets/pomerium_shared_secret` and
  `secrets/pomerium_cookie_secret` by `_b64secret`, with a trailing newline.
* Checked on the Pomerium image `compose.yaml` pins: it reads `SHARED_SECRET_FILE`,
  `COOKIE_SECRET_FILE` and `IDP_CLIENT_SECRET_FILE` from the environment; it refuses a shared
  secret file with a trailing newline ("shared secret contains whitespace"); it stops at start
  when the shared or cookie secret file is missing, but not when the IdP client secret file is;
  it starts with empty shared and cookie secret files; it serves lan-only with an empty IdP
  client secret file.
* `tests/e2e/mock_idp.py` issues tokens without checking the client secret.
* The owner's install runs on SQLite: its `data/app.env` has no `postgresql` URL.
* Checked against the TimescaleDB image `compose.yaml` pins: SQLAlchemy's asyncpg dialect, given
  a URL with no password, connects with the password from the file `PGPASSFILE` names, and fails
  to authenticate when that file is missing.

## Behaviors

1. **The database password is a password file.** Under the `timescale` profile, setup writes
   `SENSABLE_DATABASE_URL=postgresql+asyncpg://<user>@timescale:5432/<db>` (no password) to
   `data/app.env`, and `secrets/pgpass` holding the one line
   `timescale:5432:<db>:<user>:<password>`, mode 0600, each field with `\` and `:` escaped by a
   backslash, as the password file format and asyncpg both read them. Under SQLite,
   `secrets/pgpass` is empty.
2. **The app reads it.** A top-level `pgpass` secret is declared from `secrets/pgpass`; the
   `x-app` anchor in `compose.yaml` lists it beside `vapid_private`, and the `x-app-env` anchor
   sets `PGPASSFILE: /run/secrets/pgpass`. Both colors inherit both.
3. **Pomerium's secrets are files.** Setup writes `secrets/pomerium_shared_secret`,
   `secrets/pomerium_cookie_secret` and `secrets/pomerium_idp_client_secret`, each mode 0600 and
   with no trailing newline.
   * Under `pomerium` and `lan-only`, the shared and cookie secrets keep the values already
     generated, an existing file with a trailing newline being rewritten without it, and are
     generated when the file is missing or empty.
   * Under `jwt-header`, setup creates either file empty when it is missing and leaves an
     existing one as it is.
   * The IdP client secret file holds `SENSABLE_IDP_CLIENT_SECRET` under the `pomerium` verifier
     and is empty under every other, in every mode.
4. **Pomerium reads them.** The `pomerium` service declares the three as secrets and sets
   `SHARED_SECRET_FILE`, `COOKIE_SECRET_FILE` and `IDP_CLIENT_SECRET_FILE` to their
   `/run/secrets/` paths.
5. **A new secret recreates Pomerium.** The `pomerium` service's `env_file` is
   `data/pomerium.env` with `required: false`, which setup writes with only
   `SENSABLE_INPUTS_SHA256`, a hash of the three files.
6. **The old file goes.** Setup deletes `secrets/pomerium.env` when it exists, and nothing writes
   or reads it again. The specs that describe it, [lan-only-stack.md](lan-only-stack.md) and
   [config-reload.md](config-reload.md), and [hardening-items.md](hardening-items.md)'s Deferred
   entry for these secrets, gain a note pointing here; the tests that stub it stop doing so.
7. **The mock IdP checks the client secret.** `tests/e2e/mock_idp.py` refuses a token request
   whose client secret, sent either way its discovery document offers, is not the one the e2e
   stack configures.

## Upgrading

`./sensable standup` does not run setup, and Docker refuses to start the new color while
`secrets/pgpass` is missing ("bind source path does not exist"). Setup runs inside the app
image (`cmd_setup` in `sensable`), which it builds only when the tag is missing, so it has to
run after the new image is built. An install upgrades in this order:

1. `./sensable build`, which builds the new image under the tag both colors share. Running
   containers keep the image they started from.
2. `./sensable setup`, which now runs the new setup and writes the new files. A running Pomerium
   keeps the environment it started with, so deleting `secrets/pomerium.env` does not stop it.
3. `./sensable standup`, `cutover` and `retire`, as for any release.
4. `./sensable up`, which recreates Pomerium from its files; sign-in pauses while it restarts.

The changelog entry says so.

## Acceptance criteria

1. Setup under `timescale` writes a `data/app.env` whose `SENSABLE_DATABASE_URL` has no password,
   and which contains the password nowhere; `secrets/pgpass` holds the line Behavior 1 names,
   mode 0600, with a `:` and a `\` in the user name escaped. Under SQLite, `secrets/pgpass`
   exists and is empty.
2. Setup under `pomerium` writes the three Pomerium files with the values Behavior 3 names, mode
   0600 and no trailing newline; an earlier `secrets/pomerium_shared_secret` with a newline keeps
   its value without the newline.
3. Setup under `lan-only` and `jwt-header` leaves the IdP client secret file empty, also after a
   run under `pomerium`. Under `jwt-header` on a fresh root the three files exist and are empty;
   a later run under `pomerium` generates the shared and cookie secrets into them.
4. Setup leaves no `secrets/pomerium.env`, deleting an earlier one, and writes
   `data/pomerium.env` whose hash changes when the IdP client secret in `.env` changes.
5. `docker compose --profile '*' config` gives `pomerium` the three secrets, the three `_FILE`
   variables, and `data/pomerium.env` as its only `env_file`, not required; it gives `app-blue`
   and `app-green` the `pgpass` secret beside `vapid_private`, and `PGPASSFILE`.
6. After setup under `pomerium` with `timescale`, `docker compose --profile '*' config` contains
   none of the four secret values. That output holds every service's environment, `env_file`
   included, which is what `docker inspect` shows beside the image's own `ENV`, and
   `app/Dockerfile`'s `ENV` holds no secret.
7. On real Docker, a new hash in `data/pomerium.env` recreates `pomerium` on `up -d`, and a
   secret file's content alone does not (as `test_a_new_token_hash_recreates_cloudflared` shows
   for cloudflared).
8. The pinned Pomerium image, run as the test runner's user as Compose runs it, serves lan-only
   from the files setup writes (`tests/ci/test_lan_only_pomerium.py`, moved from an env file to
   these files).
9. A real-Docker test in `tests/ci`, which the local suite's `ci` step runs: the app's storage,
   given the URL and `secrets/pgpass` setup writes, connects to the pinned TimescaleDB image with
   `PGPASSFILE` set, and fails to with the file missing.
10. On the e2e stack, `docker inspect` of the running `pomerium` and `app-blue` containers shows
    none of the secret values setup wrote, and a user signs in through the mock IdP, which
    refuses a token request with the wrong client secret.

## Out of scope

* What Pomerium does under `jwt-header` ([#270](https://github.com/sjlxndr/sensable/issues/270)).
  This change only makes the three files exist there.
* Secrets in `.env` itself, which the operator writes and setup reads.
* Any secret that already reaches its container as a file (the tunnel token, VAPID key,
  transports' MQTT passwords, the Postgres server's own password file).

## Deferred

None.

## Assumptions

* A Compose secret from a file is a bind mount that keeps the host file's owner and mode, so the
  app, which runs as `SENSABLE_UID`, reads the 0600 `secrets/pgpass` as it already reads the
  0600 `secrets/vapid_private.pem`. asyncpg ignores a password file with group or world access,
  and one it cannot open, with no message beyond the server's "password authentication
  failed", so 0600 and the owner are required, not only tidy. Rootless Docker or userns-remap
  would falsify this; `docker compose exec app-blue stat -c '%u %a' /run/secrets/pgpass` shows
  it on an install.
* No hash covers `secrets/pgpass`, so an edit to `secrets/postgres_password.txt` no longer
  recreates the app on `up -d`, as it did through the URL. Such an edit already breaks the
  install, since the database keeps the password it was created with; the first setup after
  this change rewrites `data/app.env`, which recreates the app anyway.
* The owner's install runs on SQLite, so the deploy shows the Pomerium half; the database half
  rests on criteria 1, 5, 6 and 9, not on a running TimescaleDB app.
* `secrets/pomerium_shared_secret` and `secrets/pomerium_cookie_secret` keep their names, so an
  install's existing secrets, and the sessions they sign, survive the upgrade.
