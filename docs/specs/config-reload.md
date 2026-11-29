# Spec: `./zbui up` applies config changes to a running stack

Status: implemented (issue #42).

**Audience:** whoever implements or reviews the fix for #42, and later whoever changes how a
service reads its configuration. It says which files each service reads, when, and how a change
to one reaches a running container.

## Problem

`./zbui up` runs setup and then `docker compose up -d`. Setup's `_write` in
`app/src/zbui/setup.py` leaves a file alone when its content is unchanged, and otherwise writes
a temporary file and renames it over the old one, which gives the file a new inode.
`compose.yaml` mounts some of these files on their own (single-file bind mounts), and such a
mount keeps pointing at the old inode. `up -d` recreates only services whose Compose definition
changed, so a running container goes on reading the old file.

Seen on 2026-11-28: after `ZBUI_Z2M_PROXY_ROUTE=true` and `./zbui up`, Pomerium answered 404 for
`z2m.<domain>` until `docker compose restart pomerium`.

Two services also read files only at start, so even a fresh mount would not reach them: the app
reads `config/zbui.yaml`, and Mosquitto reads its generated users and ACL.

Requirement, from the issue: after changing `.env` or `config/zbui.yaml` and running
`./zbui up`, the running stack serves the new config, with a test that would fail today.

## Behavior

| Service | Reads | When | How a change reaches it |
|---|---|---|---|
| `pomerium` | `data/pomerium/config.yaml` | watches it and reloads in place (see Assumptions for what was exercised) | `compose.yaml` mounts the directory `./data/pomerium` at `/pomerium` (read-only) instead of the file, so the replaced file is visible and Pomerium reloads it without a restart |
| `app` | `config/zbui.yaml` | at start | setup writes `ZBUI_INPUTS_SHA256` into `data/app.env`, the app's `env_file`, so Compose recreates the app when the file changes |
| `mosquitto` | `data/mosquitto/config/passwd`, `data/mosquitto/config/acl`, `deploy/mosquitto/mosquitto.conf` | at start | setup writes `ZBUI_INPUTS_SHA256` into a new `data/mosquitto.env` (mode 0600, like `data/app.env`), which becomes Mosquitto's `env_file` with `required: false`, so Compose recreates Mosquitto when any of the three changes |

Pomerium's other generated file, `secrets/pomerium.env`, is already its `env_file`, so Compose
recreates Pomerium when it changes (for example, a new IdP client secret). That needs no change.

`ZBUI_INPUTS_SHA256` is the SHA-256 over the service's input files in the order listed, each
contributing its path relative to the repo root, a NUL byte, its contents and a NUL byte. The app
ignores it (`Settings` has `extra="ignore"`) and Mosquitto never reads its environment. A
missing input is an error, not an empty hash: setup already fails without `config/zbui.yaml`,
the repo ships `mosquitto.conf`, and setup writes `passwd` and `acl` before hashing them.

`required: false` keeps every other command working on an install that has pulled this change
but not yet run setup: `./zbui down`, `status` and `logs` load the Compose file, and Compose
refuses a missing required `env_file`. It needs Compose 2.24 or later, which becomes the
minimum for every mode, not only `ZBUI_TLS=proxy`.

When no input changed, the env files are byte-identical, setup does not rewrite them, and
`up -d` leaves every container running. The mechanism lives in setup and `compose.yaml`, so
`./zbui setup` followed by a plain `docker compose up -d` behaves the same as `./zbui up`.

The first `./zbui up` after this change lands recreates `pomerium`, `app` and `mosquitto` once,
because their Compose definitions change. When Mosquitto is recreated, its clients (the app,
Zigbee2MQTT, the simulator) reconnect.

The docs that told operators to restart services after a config change say `./zbui up` is
enough, except after a `ZBUI_TLS` or IdP change, where they keep `./zbui restart pomerium` until
#48 shows an in-place reload works: the README's Configuration section (`./zbui restart pomerium
app`, and `mosquitto` after a base-topic or `dev` profile change), `docs/idp/README.md` and
`docs/local-tls.md`. `docs/hardware-day.md` step 7 uses `./zbui up` after a rule change instead
of `./zbui restart app`.

## Scope

### In scope (acceptance criteria)

Criteria 1 to 4 run against the real stack in `tests/e2e/proxy.sh`, after the existing checker
run and before the stack is stopped for the "zbui stopped" check. Each changes one thing, runs
`./zbui up`, then waits until the services report healthy (bounded at 60 s) before asserting.
Checks made from the checker container use new `proxy_check.sh` modes, alongside `down`:

1. Setting `ZBUI_Z2M_PROXY_ROUTE=true` in `.env` makes Pomerium answer
   `http://zbui-pomerium:80/` with `Host: z2m.zbui.localhost` by redirecting to sign-in (404
   before), within 30 s, while the Pomerium container's id stays the same. The checker container
   sends the request, as it does for its unknown-Host check.
2. Replacing `config/zbui.yaml` by renaming an edited copy over it (as an editor that saves by
   replacing does), with a different `site.name`, makes `GET /api/v1/site` return the new
   name. A new checker mode signs in through the mock IdP and reads it in the same run, since
   the cookie jar does not outlive a checker container.
3. Removing `dev` from `COMPOSE_PROFILES` makes Mosquitto refuse the simulator's credentials
   as not authorized, where before a publish to `zbsim/e2e` (a topic the simulator's ACL allows)
   succeeded. The publish runs on the host as
   `docker compose exec -T mosquitto mosquitto_pub -u simulator -P <secrets/mqtt_simulator.txt>`,
   as `./zbui pair` publishes; the secret file stays after `dev` is removed. The test matches
   the "not authorised" refusal, not only a non-zero exit, so a broker that is still starting
   cannot pass it.
4. Regression guard (passes today): a further `./zbui up` with nothing changed leaves every
   container id the same.

Criteria 5 and 6 are unit tests in `app/tests/test_setup.py`:

5. `data/app.env` and `data/mosquitto.env` each hold `ZBUI_INPUTS_SHA256` equal to the hash
   defined above over that service's inputs, and the value changes when one input changes.
6. Regression guard: `test_setup_is_idempotent` still passes with the new file. `_repo` in
   that file copies `deploy/mosquitto/mosquitto.conf` into the test repo, since setup now reads
   it.

7. The docs listed under Behavior no longer tell operators to restart services after a config
   change, except Pomerium after a `ZBUI_TLS` or IdP change (#48), and the README's Requirements
   name Compose 2.24 for every mode. `CHANGELOG.md` gets a *Fixed* line under Unreleased, and
   its *Changed* line about applying config changes is updated to match.

### Out of scope

- Zigbee2MQTT. It reads `data/z2m` through a directory mount. The values setup puts in
  `secret.yaml` change only when a secret under `secrets/` is regenerated, and Zigbee2MQTT owns
  `configuration.yaml` once setup creates it.
- The Compose secrets under `secrets/`, which setup creates once and never replaces.
- Certificates in `data/certs` (`ZBUI_TLS=local`), and the CA's name constraint (#44).
- Reloading the app's config without a restart.
- Changes that alter a Compose definition (ports, profiles, overlays, images): Compose already
  recreates those services.

### Deferred

- A TLS-mode switch (`local` to `acme`, say) or an IdP change that touches only
  `data/pomerium/config.yaml` relies on Pomerium hot-reloading its certificate, autocert and IdP
  settings, which the scratch test did not exercise (#48).
- In `local` mode, setup renews the leaf certificate in `data/certs` under the same path, so
  Pomerium's config does not change. Whether a running Pomerium picks up the new certificate is
  untested (#49).

### Assumptions

- Pomerium reloads a replaced config file in a mounted directory: on
  `pomerium/pomerium:nonroot-v0.34.2`, with a scratch container on 2026-11-28, removing a route,
  adding it back and changing `address` each took effect within 10 s of a rename-over write, with
  `config: updated config` in its log and no restart. The scratch container could not resolve
  the route's upstream (`zigbee2mqtt`) and still answered with the sign-in redirect, so the e2e
  stack, which runs no Zigbee2MQTT, can check criterion 1.
- Compose recreates a service when its `env_file` contents change and leaves it alone when they
  don't: checked on Compose 2.40.3 with a scratch project.
- The image's `/pomerium` holds only `LICENSE` and a default `config.yaml`, so mounting a
  directory there hides nothing the container needs.
- The whole `data/pomerium` directory is mounted, rather than moving the config into a new
  directory, so existing installs need no file moved. It also holds `autocert/`, which Pomerium
  already mounts read-write at `/data/autocert`.
- Mosquitto is recreated rather than sent `SIGHUP`, so both start-time readers use one mechanism.
  The app and Zigbee2MQTT reconnect to the broker on their own.
- The new env file sits at `data/mosquitto.env`, next to `data/app.env`.
- `render_mosquitto` rewrites `passwd` with fresh salts when a secret file is newer than it, so
  restoring `secrets/` without their modification times recreates Mosquitto once.
