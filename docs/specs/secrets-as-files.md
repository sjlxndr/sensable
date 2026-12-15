<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the database password and Pomerium's secrets reach their containers as files

Status: draft (issue #296)

Follows [hardening-items.md](hardening-items.md), which moved the Cloudflare tunnel token to a
file for the same reason and filed this as its Deferred item.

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
* **Compose requires every declared secret file to exist**, in every mode, including those where
  the service never starts. Setup writes each new file in every mode, empty where it is unused,
  as `render_app` already does for `mqtt_simulator.txt` and `postgres_password.txt`.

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
  secret file with a trailing newline ("shared secret contains whitespace") and stops at start
  on a missing file; it serves lan-only with an empty IdP client secret file.
* Checked against the TimescaleDB image `compose.yaml` pins: SQLAlchemy's asyncpg dialect, given
  a URL with no password, connects with the password from the file `PGPASSFILE` names, and fails
  to authenticate when that file is missing.

## Behaviors

1. **The database password is a password file.** Under the `timescale` profile, setup writes
   `SENSABLE_DATABASE_URL=postgresql+asyncpg://<user>@timescale:5432/<db>` (no password) to
   `data/app.env`, and `secrets/pgpass` holding the one line
   `timescale:5432:<db>:<user>:<password>`. Under SQLite, `secrets/pgpass` is empty.
2. **The app reads it.** The `x-app` anchor in `compose.yaml` declares a `pgpass` secret from
   `secrets/pgpass` and sets `PGPASSFILE: /run/secrets/pgpass`. Both colors inherit it.
3. **Pomerium's secrets are files.** Setup writes `secrets/pomerium_shared_secret`,
   `secrets/pomerium_cookie_secret` and `secrets/pomerium_idp_client_secret`, each mode 0600 and
   with no trailing newline. The shared and cookie secrets keep the values already generated;
   an existing file with a trailing newline is rewritten without it. The IdP client secret file
   holds `SENSABLE_IDP_CLIENT_SECRET` under the `pomerium` verifier and is empty otherwise. All
   three exist in every mode: empty where setup has never generated a value.
4. **Pomerium reads them.** The `pomerium` service declares the three as secrets and sets
   `SHARED_SECRET_FILE`, `COOKIE_SECRET_FILE` and `IDP_CLIENT_SECRET_FILE` to their
   `/run/secrets/` paths.
5. **A new secret recreates Pomerium.** The `pomerium` service's `env_file` is
   `data/pomerium.env` (not required), which setup writes with only `SENSABLE_INPUTS_SHA256`, a
   hash of the three files.
6. **The old file goes.** Setup deletes `secrets/pomerium.env` when it exists, and nothing writes
   or reads it again.

## Acceptance criteria

1. Setup under `timescale` writes a `data/app.env` whose `SENSABLE_DATABASE_URL` has no password,
   and which contains the password nowhere; `secrets/pgpass` holds the line Behavior 1 names,
   mode 0600. Under SQLite, `secrets/pgpass` exists and is empty.
2. Setup under `pomerium` writes the three Pomerium files with the values Behavior 3 names, mode
   0600 and no trailing newline; an earlier `secrets/pomerium_shared_secret` with a newline keeps
   its value without the newline. Under `jwt-header` the three exist.
3. Setup leaves no `secrets/pomerium.env`, deleting an earlier one, and writes
   `data/pomerium.env` whose hash changes when the IdP client secret in `.env` changes.
4. `docker compose --profile '*' config` gives `pomerium` the three secrets and the three
   `_FILE` variables, and no `env_file` under `secrets/`; it gives `app-blue` and `app-green` the
   `pgpass` secret and `PGPASSFILE`.
5. After setup under `pomerium` with `timescale`, `docker compose --profile '*' config` contains
   none of the four secret values.
6. The pinned Pomerium image serves lan-only from the files setup writes (the real-Docker test in
   `tests/ci/test_lan_only_pomerium.py`, moved from an env file to these files).
7. The app's storage, given the URL and `secrets/pgpass` setup writes, connects to the pinned
   TimescaleDB image with `PGPASSFILE` set.
8. On the e2e stack, `docker inspect` of the running `pomerium` and `app-blue` containers shows
   none of the secret values setup wrote.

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
  so 0600 is required, not only tidy.
* The Postgres user, database and generated password hold no `:` or `\`, which a password file
  would need escaped: the password is `token_urlsafe`, and the names are the operator's.
* The Postgres password never changes after it is generated, so the app needs no hash of
  `secrets/pgpass` to be recreated; the first setup after this change rewrites `data/app.env`,
  which recreates the app anyway.
* `secrets/pomerium_shared_secret` and `secrets/pomerium_cookie_secret` keep their names, so an
  install's existing secrets, and the sessions they sign, survive the upgrade.
