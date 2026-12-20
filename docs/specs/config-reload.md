# Spec: `./zbui up` applies config changes to a running stack

Status: implemented (issue #42). Reload checks for #48 and #49 added in PR #70.

Amended by [secrets-as-files.md](secrets-as-files.md): `secrets/pomerium.env` is gone;
Pomerium reads its secrets from files, and `data/pomerium.env` holds only their hash.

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
| `pomerium` | `data/pomerium/config.yaml`; in `local` mode also `data/certs/server.crt` and `server.key` | watches them and reloads in place (see Assumptions for what was exercised) | `compose.yaml` mounts the directories `./data/pomerium` at `/pomerium` and `./data/certs` at `/certs` (both read-only) instead of the files, so a replaced file is visible and Pomerium reloads it without a restart |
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

The docs that told operators to restart services after a config change (the README's Configuration
section, with `./zbui restart pomerium app-blue`, and `mosquitto` after a base-topic or `dev`
profile change; `docs/idp/README.md`; `docs/local-tls.md`) say `./zbui up` is enough. The exception
is a `ZBUI_TLS` change, after which they keep `./zbui restart pomerium`: an in-place switch to or
from `acme` is not tested (#69, closed as won't-test). An IdP change (#48) and a renewed leaf
certificate (#49) apply in place. `docs/hardware-day.md` step 7 uses `./zbui up` after a rule change
instead of `./zbui restart app-blue`.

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
   change, except Pomerium after a `ZBUI_TLS` change (#69), and the README's Requirements
   name Compose 2.24 for every mode. `CHANGELOG.md` gets a *Fixed* line under Unreleased, and
   its *Changed* line about applying config changes is updated to match.

Criteria 8 and 9 run against the real stack in `tests/e2e/run.sh` (`ZBUI_TLS=local`), after the
Playwright tests. Each changes one thing, runs `./zbui up`, and then checks from a container on
the `edge` network, polling for up to 30 s, that Pomerium serves the change while its container id
stays the same. For that, `run.sh` names its Compose files in `.env` (`COMPOSE_FILE`), as
`proxy.sh` does, since `./zbui` ignores a shell `COMPOSE_FILE` and would otherwise drop the e2e
overlay and recreate Pomerium. `tests/e2e/compose.e2e.yaml` gains a second mock IdP (alias
`idp2.zbui.localhost`, its own issuer, no host port) and a probe service,
`tests/e2e/reload_check.py` in the app image, both behind profiles so `proxy.sh` starts neither.
`idp2.zbui.localhost` is in `ZBUI_LOCAL_CERT_EXTRA_NAMES` from the start, since a mock IdP loads
its certificate when it starts.

8. Adding a name under `ZBUI_DOMAIN` to `ZBUI_LOCAL_CERT_EXTRA_NAMES` reissues
   `data/certs/server.crt` (the file's bytes change), and Pomerium then serves that leaf for
   `zbui.localhost` (#49).
9. Changing `ZBUI_IDP_PROVIDER_URL` from the mock IdP to a second mock IdP, at
   `https://idp2.zbui.localhost:9443`, makes sign-in from `https://zbui.localhost/` redirect to
   the second IdP, where before the change it redirected to the first (#48).
10. Each check is shown able to fail, in a run that is not committed: criterion 8 with
    `server.crt` and `server.key` mounted on their own at `/certs`, criterion 9 with
    `config.yaml` mounted on its own at `/pomerium`. Setup's rename-over leaves those mounts on
    the old file, so Pomerium keeps serving the old leaf or the old IdP.
11. `docs/specs/local-ca-names.md` no longer gives an untested Pomerium reload as a reason for
    `./zbui restart` after the CA is replaced; the app still loads the CA only at start, so the
    restart stays.

### Out of scope

- Zigbee2MQTT. It reads `data/z2m` through a directory mount. The values setup puts in
  `secret.yaml` change only when a secret under `secrets/` is regenerated, and Zigbee2MQTT owns
  `configuration.yaml` once setup creates it.
- The Compose secrets under `secrets/`, which setup creates once and never replaces.
- The local CA's name constraint (#44, `docs/specs/local-ca-names.md`).
- Reloading the app's config without a restart.
- Changes that alter a Compose definition (ports, profiles, overlays, images): Compose already
  recreates those services.

### Deferred

- Switching `ZBUI_TLS` to or from `acme` with `ZBUI_DOMAIN` unchanged touches only
  `data/pomerium/config.yaml`, and with `autocert` on Pomerium asks a real ACME server for a
  certificate, which the e2e must not do (#69). Closed as won't-test on 2026-12-19: a test needs a
  local ACME server, and Sensable has no setting that points Pomerium at one, for one restart the
  docs already ask for.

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
- Pomerium applies a renewed leaf and an IdP URL change in place: on
  `pomerium/pomerium:nonroot-v0.34.2`, with a scratch stack on 2026-11-29, a reissued
  `data/certs/server.crt` was served within 1 s of `./zbui up`, and after
  `ZBUI_IDP_PROVIDER_URL` moved to a second mock IdP, sign-in redirected there within 1 s, both
  with the same container.
- The provider URL stands for the IdP settings in `config.yaml` (`idp_provider`,
  `idp_client_id`, `idp_provider_url`), which reach Pomerium the same way. The client secret is in
  `secrets/pomerium.env`, Pomerium's `env_file`, so a change to it recreates Pomerium.
- Adding an extra name stands for a renewal near expiry: both reissue the leaf through the same
  writes in `render_local_ca`. Those rename `server.crt` and `server.key` one after the other, so
  Pomerium can briefly see a new certificate with the old key; the 30 s poll covers that.
- #48 is closed by the IdP half: its done-when asks for one of its two examples, and the
  `ZBUI_TLS` half moves to #69.
- A `ZBUI_DOMAIN` change recreates Pomerium whatever else changed, because `compose.yaml` uses it
  in Pomerium's network aliases.
