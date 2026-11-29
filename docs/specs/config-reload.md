# Spec: `./zbui up` applies config changes to a running stack

Status: draft (issue #42).

**Audience:** whoever implements or reviews the fix for #42, and later whoever changes how a
service reads its configuration. It says which files each service reads, when, and how a change
to one reaches a running container.

## Problem

`./zbui up` runs setup and then `docker compose up -d`. Setup's `_write` in
`app/src/zbui/setup.py` saves each file it renders by writing a temporary file and renaming it
over the old one, which gives the file a new inode. `compose.yaml` mounts some of these files on
their own (single-file bind mounts), and such a mount keeps pointing at the old inode. `up -d`
recreates only services whose Compose definition changed, so a running container goes on
reading the old file.

Seen on 2026-11-28: after `ZBUI_Z2M_PROXY_ROUTE=true` and `./zbui up`, Pomerium answered 404 for
`z2m.<domain>` until `docker compose restart pomerium`.

Two services also read files only at start, so even a fresh mount would not reach them: the app
reads `config/zbui.yaml`, and Mosquitto reads its generated users and ACL.

Requirement, from the issue: after changing `.env` or `config/zbui.yaml` and running
`./zbui up`, the running stack serves the new config, with a test that would fail today.

## Behavior

| Service | Reads | When | How a change reaches it |
|---|---|---|---|
| `pomerium` | `data/pomerium/config.yaml` | watches it and reloads in place | `compose.yaml` mounts the directory `./data/pomerium` at `/pomerium` (read-only) instead of the file, so the replaced file is visible and Pomerium reloads it without a restart |
| `app` | `config/zbui.yaml` | at start | setup writes `ZBUI_INPUTS_SHA256` into `data/app.env`, the app's `env_file`, so Compose recreates the app when the file changes |
| `mosquitto` | `data/mosquitto/config/passwd`, `data/mosquitto/config/acl`, `deploy/mosquitto/mosquitto.conf` | at start | setup writes `ZBUI_INPUTS_SHA256` into a new `data/mosquitto.env`, which becomes Mosquitto's `env_file`, so Compose recreates Mosquitto when any of the three changes |

`ZBUI_INPUTS_SHA256` is the SHA-256 over the service's input files in the order listed, each
contributing its path relative to the repo root, a NUL byte, its contents and a NUL byte. The app
ignores it (`Settings` has `extra="ignore"`) and Mosquitto never reads its environment.

When no input changed, the env files are byte-identical, setup does not rewrite them, and
`up -d` leaves every container running. The mechanism lives in setup and `compose.yaml`, so
`./zbui setup` followed by a plain `docker compose up -d` behaves the same as `./zbui up`.

The first `./zbui up` after this change lands recreates `pomerium`, `app` and `mosquitto` once,
because their Compose definitions change.

The docs that tell operators to run `./zbui restart pomerium app` after a config change (the
README's Configuration section, `docs/idp/README.md`, `docs/local-tls.md`) say `./zbui up` is
enough. `docs/hardware-day.md` step 7 uses `./zbui up` after a rule change instead of
`./zbui restart app`.

## Scope

### In scope (acceptance criteria)

Criteria 1 to 4 run against the real stack in `tests/e2e/proxy.sh`, after its existing checks,
each followed by `./zbui up`:

1. Setting `ZBUI_Z2M_PROXY_ROUTE=true` in `.env` makes Pomerium answer a request for
   `z2m.zbui.localhost` with a redirect to sign-in (404 before), within 30 s, while the Pomerium
   container's id stays the same.
2. Replacing `config/zbui.yaml` with a copy whose `site.name` differs makes
   `GET /api/v1/site` (signed in) return the new name.
3. Removing `dev` from `COMPOSE_PROFILES` makes Mosquitto refuse a publish with the simulator's
   credentials, which it accepted before.
4. A further `./zbui up` with nothing changed leaves every container id the same.

Criteria 5 and 6 are unit tests in `app/tests/test_setup.py`:

5. `data/app.env` and `data/mosquitto.env` each hold `ZBUI_INPUTS_SHA256` equal to the hash
   defined above over that service's inputs, and the value changes when one input changes.
6. `test_setup_is_idempotent` still passes with the new file.

7. The docs listed under Behavior no longer tell operators to restart services after a config
   change.

### Out of scope

- Zigbee2MQTT. Setup rewrites `data/z2m/secret.yaml` only when a secret file under `secrets/`
  is deleted and regenerated, and Zigbee2MQTT owns `configuration.yaml` once setup creates it.
- The Compose secrets under `secrets/`, which setup creates once and never replaces.
- Certificates in `data/certs` (`ZBUI_TLS=local`), and the CA's name constraint (#44).
- Reloading the app's config without a restart.
- Changes that alter a Compose definition (ports, profiles, overlays, images): Compose already
  recreates those services.

### Deferred

- In `local` mode, setup renews the leaf certificate in `data/certs` under the same path, so
  Pomerium's config does not change. Whether a running Pomerium picks up the new certificate is
  untested.

### Assumptions

- Pomerium reloads a replaced config file in a mounted directory: on
  `pomerium/pomerium:nonroot-v0.34.2`, with a scratch container on 2026-11-28, removing a route,
  adding it back and changing `address` each took effect within 10 s of a rename-over write, with
  `config: updated config` in its log and no restart.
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
