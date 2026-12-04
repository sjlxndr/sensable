# Spec: app settings reach the app from `.env`

Status: in progress.

**Audience:** whoever implements or reviews step 1 of
[the configurability plan](../plans/configurability.md) (items X1, E2 and X4, issues #147 and
#40), and later whoever adds an app setting or changes `render_app` in `app/src/zbui/setup.py`.
It says which `ZBUI_*` settings an operator may set in `.env`, how setup checks them, and how
they reach the app.

## Problem

The `app` service in `compose.yaml` gets its environment from `data/app.env`, which `zbui setup`
writes, plus four fixed entries (`TZ`, `ZBUI_CONFIG_FILE`, `ZBUI_MQTT_PASSWORD_FILE`,
`ZBUI_VAPID_PRIVATE_KEY_FILE`). `.env` is not passed through. `render_app` writes a fixed set of
keys, so any other field of `Settings` in `app/src/zbui/config.py` can be changed only by editing
`compose.yaml`.

Three consequences:

1. **`ZBUI_AUTH_VERIFIER=jwt-header` cannot start (#147).** `build_verifier` in
   `app/src/zbui/auth/__init__.py` raises "ZBUI_AUTH_JWKS_URL is required for
   auth_verifier=jwt-header", and setup writes `ZBUI_AUTH_JWKS_URL` only for `pomerium`. The
   header name, email claim, algorithms, audience and issuer that mode uses are unreachable too.
2. **`lan-only` cannot be narrowed.** `ZBUI_AUTH_LAN_CIDRS` and `ZBUI_AUTH_LAN_EMAIL` are
   unreachable, so lan-only always trusts every private range.
3. **Operational settings are unreachable:** `ZBUI_LOG_LEVEL`, `ZBUI_METRICS_ENABLED`,
   `ZBUI_API_DOCS_ENABLED`, `ZBUI_COMMAND_RESEND_AFTER` and `ZBUI_COMMAND_MAX_SENDS`,
   although `CHANGELOG.md` presents the two command settings and `ZBUI_API_DOCS_ENABLED` as
   settings, and `README.md` says the API docs need `ZBUI_API_DOCS_ENABLED=true`.
   (`CONTRIBUTING.md` sets it for a bare `zbui serve`, where the shell's environment does reach
   the app.)

Setup also does not check `ZBUI_AUTH_VERIFIER` itself: a misspelled value is written to
`data/app.env` and the app fails at start.

Separately, `.env.example` leaves out `ZBUI_Z2M_DOMAIN` and `ZBUI_LOCAL_CERT_EXTRA_NAMES`, which
setup reads (plan item X4), and `app/tests/test_setup.py` has no test of `ZBUI_TLS=tunnel`'s
rendered JWKS URL and listener (#40).

## Behavior

1. **Pass-through settings.** Setup reads these from `.env` and, when one is set to a non-empty
   value, writes it to `data/app.env`. An unset or empty one is left out, so the app uses its
   default from `Settings`.

   | Variable | Allowed when `ZBUI_AUTH_VERIFIER` is |
   |---|---|
   | `ZBUI_LOG_LEVEL`, `ZBUI_METRICS_ENABLED`, `ZBUI_API_DOCS_ENABLED`, `ZBUI_COMMAND_RESEND_AFTER`, `ZBUI_COMMAND_MAX_SENDS` | any |
   | `ZBUI_AUTH_JWKS_URL`, `ZBUI_AUTH_AUDIENCE`, `ZBUI_AUTH_ISSUER`, `ZBUI_AUTH_JWT_HEADER`, `ZBUI_AUTH_EMAIL_CLAIM`, `ZBUI_AUTH_ALGORITHMS` | `jwt-header` |
   | `ZBUI_AUTH_LAN_CIDRS`, `ZBUI_AUTH_LAN_EMAIL` | `lan-only` |

2. **A setting for another mode is refused.** Setting a variable from the second or third row
   while `ZBUI_AUTH_VERIFIER` is something else fails setup, naming the variable and the verifier
   it belongs to. The app would ignore it, and an operator who set it expects it to do something.
3. **`jwt-header` requires `ZBUI_AUTH_JWKS_URL` and `ZBUI_AUTH_AUDIENCE`.** Setup fails naming
   whichever is missing. `ZBUI_AUTH_ISSUER` stays optional.
4. **Lists are comma-separated in `.env`.** `ZBUI_AUTH_ALGORITHMS` and `ZBUI_AUTH_LAN_CIDRS` are
   written as `RS256,ES256` and `10.0.0.0/8,192.168.1.0/24`; surrounding spaces and empty items
   are dropped. Setup writes them to `data/app.env` as a JSON array in single quotes, the form
   both Compose's env file parser and `pydantic-settings` read as one list.
5. **Setup checks every value the way the app will.** Setup builds a `Settings` with the
   values it is about to write to `data/app.env` as keyword arguments (lists as lists), so the
   checks live in one place, the model. A value the model refuses fails setup with the
   variable's name and the model's message, and no file under `data/` is written. That
   includes `ZBUI_AUTH_VERIFIER` itself. The model gains three checks it lacks today, which the
   app then also applies at start:
   - `log_level` is one of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`, in any case.
   - Each `auth_lan_cidrs` entry parses with `ipaddress.ip_network`.
   - Each `auth_algorithms` entry is an asymmetric JWS algorithm: `RS256`, `RS384`, `RS512`,
     `PS256`, `PS384`, `PS512`, `ES256`, `ES384`, `ES512` or `EdDSA`.
6. **Nothing changes for `pomerium`.** Setup still derives the JWKS URL, audience, issuer and CA
   file from `ZBUI_DOMAIN` and `ZBUI_TLS`, and the Pomerium verifier still uses its fixed header
   and `ES256`.
7. **`.env.example` documents** every variable in rule 1, grouped with the setting it qualifies,
   plus `ZBUI_Z2M_DOMAIN` and `ZBUI_LOCAL_CERT_EXTRA_NAMES`.

## Threat model

`jwt-header` hands authentication to a proxy the operator runs; the app verifies a JWT that
arrives on every request from the network.

- **What crosses the boundary:** the header named by `ZBUI_AUTH_JWT_HEADER`, from any client
  that reaches the app, and the key set fetched from `ZBUI_AUTH_JWKS_URL`.
- **Who controls it:** the client controls the header; the operator's proxy (or its vendor)
  controls the key set.
- **What must be refused:**
  - A setup with no audience to check (rule 3). An issuer's key set signs tokens for every
    application behind that issuer; without an audience check, a token for another application
    is accepted here.
  - `none` and the symmetric `HS*` algorithms (rule 5): with a public key set, accepting `HS256`
    invites algorithm confusion, and `none` accepts unsigned tokens.
  - A lan-only CIDR that does not parse (rule 5), which would otherwise stop the app at start
    rather than at setup.

`.env` is the operator's own file, so its values are not themselves a trust boundary.

The repository's CI is the local suite (ADR-0019), which runs `pip-audit`, `npm audit` and
gitleaks: dependency and secret scanning are present.

## Scope

### In scope (acceptance criteria)

Tests 1 to 8 are in `app/tests/test_setup.py` and run `run` on a scratch repo. Test 9 is in
`app/tests/test_config.py`.

1. A `jwt-header` `.env` with every variable in its row writes each to `data/app.env`, with
   `ZBUI_AUTH_ALGORITHMS` as a JSON array. Loading `Settings` from that file's values and
   calling `build_verifier` gives a `JwtHeaderVerifier` with that header, audience, issuer,
   algorithms and email claim. Fails today.
2. `jwt-header` without `ZBUI_AUTH_JWKS_URL`, and without `ZBUI_AUTH_AUDIENCE`, each exits 2
   naming the variable and writes no `data/app.env`. Fails today.
3. A `jwt-header` variable with `pomerium`, and a lan-only variable with `jwt-header`, each exits
   2 naming the variable and its verifier. Fails today.
4. The five general variables pass through; with none set, or each set to an empty value,
   `data/app.env` holds none of them. With `jwt-header`, `ZBUI_AUTH_ALGORITHMS= RS256 , ,ES256`
   is written as `["RS256","ES256"]`. Fails today for the pass-through and the list.
5. Each of these exits 2 naming the variable: `ZBUI_LOG_LEVEL=verbose`,
   `ZBUI_COMMAND_MAX_SENDS=0`, `ZBUI_METRICS_ENABLED=maybe`, `ZBUI_AUTH_LAN_CIDRS=10.0.0.0/33`,
   `ZBUI_AUTH_ALGORITHMS=HS256`, `ZBUI_AUTH_ALGORITHMS=none`, `ZBUI_AUTH_VERIFIER=bogus`. Fails
   today.
6. A `lan-only` `.env` with both variables writes them, and `build_verifier` on the loaded
   `Settings` gives a `LanOnlyVerifier` with those networks and that email. Fails today.
7. `ZBUI_TLS=tunnel` renders Pomerium on `:80` with `insecure_server`, `ZBUI_AUTH_JWKS_URL`
   `http://<domain>/.well-known/pomerium/jwks.json`, no `ZBUI_AUTH_JWKS_CA_FILE`, and
   `ZBUI_PUBLIC_URL` `https://<domain>` (#40). Passes today; it pins existing behavior.
8. `pomerium` output is unchanged: the existing proxy-mode test still passes.
9. `Settings` refuses a bad log level, CIDR and algorithm when built from the environment, so
   the app refuses them at start too. Fails today.
10. The `data/app.env` that setup writes for test 1 is read by Compose as the same values:
    checked once on this host with `docker compose config` against a stub service, recorded in
    the PR. Not a unit test: it needs Docker.
11. `.env.example` documents rule 7's variables; `CHANGELOG.md` has a *Fixed* line (#147) and an
    *Added* line (the pass-through settings). Plan items X1, X2, X4 and E2 point at this spec.

### Out of scope

- `ZBUI_MQTT_HOST`, `ZBUI_MQTT_PORT` and `ZBUI_MQTT_USERNAME`. Setup renders the broker's
  password file and ACL for the bundled Mosquitto and the `zbui` user; pointing the app
  elsewhere also needs a `compose.yaml` edit (the `mosquitto` dependency, the password secret),
  so a `.env` route alone would only produce a mismatch. They stay fixed; plan item E2 says so.
- `ZBUI_AUTH_JWKS_CA_FILE` for `jwt-header`: the app container mounts only `data/certs`, and no
  document in `docs/` describes a `jwt-header` setup, with a private CA or without one.
- Whether `jwt-header` and `lan-only` still start Pomerium. Unchanged here.
- `ZBUI_MQTT_BASE_TOPIC`, `ZBUI_IMAGE` and `ZBUI_VERSION` in `.env.example`: `./zbui` reads them
  from the shell, not `.env` (#150), so documenting them would mislead until that is fixed.
- `ZBUI_UID` and `ZBUI_GID`: read from the shell only when `./zbui` runs as root, by design.
  They are not `.env` settings.
- Unknown `ZBUI_*` names in `.env`: still ignored.

### Deferred

None yet.

### Assumptions

- Rule 2 refuses rather than ignores: a setting with no effect that is silently accepted is the
  defect #147 already is.
- The issuer stays optional for `jwt-header`: the key set already pins the signer, and the
  audience is what separates this application from others behind the same issuer.
- The algorithm list in rule 5 is RFC 7518's asymmetric algorithms plus `EdDSA` (RFC 8037).
  PyJWT also offers `ES256K` and `ES521`; they are left out until a proxy needs one.
  `pomerium` keeps `ES256` fixed.
- Lists are comma-separated in `.env` because `.env.example` already uses that form for
  `COMPOSE_PROFILES` and `ZBSIM_DEVICES`, and setup reads `ZBUI_LOCAL_CERT_EXTRA_NAMES` that
  way; JSON stays an internal detail of `data/app.env`.
- The checks of rule 5 sit in `Settings` rather than in setup, so the app and setup cannot
  disagree. Setup runs in the app image, so it has the same model.
