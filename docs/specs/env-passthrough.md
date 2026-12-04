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

   Values are read the way setup reads every other variable (`Env.get` in
   `app/src/zbui/setup.py`: `.env`, then setup's own process environment).
2. **A setting for another mode is refused.** Setting a variable from the second or third row
   to a non-empty value while `ZBUI_AUTH_VERIFIER` is something else fails setup, naming the
   variable and the verifier it belongs to. The app would ignore it, and an operator who set it
   expects it to do something. An empty one is unset (rule 1) and not refused.
3. **`jwt-header` requires `ZBUI_AUTH_JWKS_URL` and `ZBUI_AUTH_AUDIENCE`,** and the URL must
   start with `https://`. Setup fails naming the variable. `ZBUI_AUTH_ISSUER` stays optional.
   These are setup's checks, not the model's: `Settings` also carries Pomerium's derived values,
   whose JWKS URL is `http://` inside Docker in `tunnel` and `proxy` modes.
4. **Lists are comma-separated in `.env`.** `ZBUI_AUTH_ALGORITHMS` and `ZBUI_AUTH_LAN_CIDRS` are
   written as `RS256,ES256` and `10.0.0.0/8,192.168.1.0/24`; surrounding spaces and empty items
   are dropped. Setup writes them to `data/app.env` as a JSON array, the form `pydantic-settings`
   reads from the environment as a list.
5. **Values reach the app unchanged.** Setup writes each pass-through value to `data/app.env`
   in single quotes, which Compose's env file parser reads literally: no `$` interpolation and
   no ` #` comment. A value containing a single quote is refused, since that form cannot carry
   one.
6. **Setup checks every value the way the app will.** Setup builds a `Settings` from the values
   it is about to write to `data/app.env`, passed as keyword arguments (lists as lists), and
   from nothing else: the process environment does not reach that model. So the checks live in
   one place, the model. A value the model refuses fails setup with the variable's `ZBUI_*` name
   and the model's message, and no file under `data/` is written. That includes
   `ZBUI_AUTH_VERIFIER` itself. The model gains checks it lacks today, which the app then also
   applies at start:
   - `log_level` is one of `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`, in any case.
   - `auth_lan_cidrs` has at least one entry, and each parses with `ipaddress.ip_network` and
     is private (`is_private`). `0.0.0.0/0` is refused: lan-only grants admin with no login.
   - `auth_algorithms` has at least one entry, and each is an asymmetric JWS algorithm:
     `RS256`, `RS384`, `RS512`, `PS256`, `PS384`, `PS512`, `ES256`, `ES384`, `ES512` or `EdDSA`.
7. **Nothing changes for `pomerium`.** Setup still derives the JWKS URL, audience, issuer and CA
   file from `ZBUI_DOMAIN` and `ZBUI_TLS`, and the Pomerium verifier still uses its fixed header
   and `ES256`.
8. **`.env.example` documents** every variable in rule 1, grouped with the setting it qualifies,
   plus `ZBUI_Z2M_DOMAIN` and `ZBUI_LOCAL_CERT_EXTRA_NAMES`.

## Threat model

`jwt-header` hands authentication to a proxy the operator runs; the app verifies a JWT that
arrives on every request from the network. `lan-only` hands it to the network itself.

- **What crosses the boundary:** the header named by `ZBUI_AUTH_JWT_HEADER`, from any client
  that reaches the app; the key set fetched from `ZBUI_AUTH_JWKS_URL`; in `lan-only`, the
  client's address.
- **Who controls it:** the client controls the header and its address; the operator's proxy
  (or its vendor) controls the key set, and whoever sits on the path to it can alter a key set
  fetched over plain HTTP.
- **What must be refused:**
  - A `jwt-header` setup with no audience to check (rule 3). An issuer's key set signs tokens
    for every application behind that issuer; without an audience check, a token for another
    application is accepted here.
  - A key set URL that is not `https://` (rule 3): a substituted key set accepts any token.
  - `none` and the symmetric `HS*` algorithms (rule 6). An unsigned token already fails
    PyJWT's key lookup by `kid` before its algorithm is checked; refusing them is defense in
    depth.
  - An empty algorithm list (rule 6), which rejects every request at run time instead of at
    setup.
  - A lan-only network that is not private, `0.0.0.0/0` included, and an empty list (rule 6).
    The first grants admin to anyone; the second locks everyone out at run time.

`.env` is the operator's own file, so its values are not themselves a trust boundary.

The repository's CI is the local suite (ADR-0019), which runs `pip-audit`, `npm audit` and
gitleaks: dependency and secret scanning are present.

## Scope

### In scope (acceptance criteria)

Tests 1 to 8 are in `app/tests/test_setup.py` and run `run` on a scratch repo, with no
`ZBUI_*` variable in the test's process environment. Test 9 is in `app/tests/test_config.py`.
"Loading `Settings` from `data/app.env`" means putting that file's values, as `parse_env` reads
them, into the process environment and calling `Settings()`: the path the app takes.

1. A `jwt-header` `.env` with every variable in its row writes each to `data/app.env`, with
   `ZBUI_AUTH_ALGORITHMS` as a JSON array. Loading `Settings` from `data/app.env` and calling
   `build_verifier` gives a `JwtHeaderVerifier` with that header, audience, issuer, algorithms
   and email claim. An audience holding `$` and ` #` arrives unchanged. Fails today.
2. `jwt-header` without `ZBUI_AUTH_JWKS_URL`, without `ZBUI_AUTH_AUDIENCE`, and with an
   `http://` JWKS URL, each exits 2 naming the variable and writes no `data/app.env`. Fails
   today.
3. A non-empty `jwt-header` variable with `pomerium`, and a non-empty lan-only variable with
   `jwt-header`, each exits 2 naming the variable and its verifier. An empty
   `ZBUI_AUTH_JWKS_URL=` with `pomerium` is accepted. Fails today.
4. The five general variables pass through; with none set, or each set to an empty value,
   `data/app.env` holds none of them. With `jwt-header`, `ZBUI_AUTH_ALGORITHMS= RS256 , ,ES256`
   is written as `["RS256","ES256"]`. Fails today for the pass-through and the list.
5. Each of these exits 2, names the `ZBUI_*` variable and writes no `data/app.env`. Each starts
   from a `.env` that passes setup with the named verifier, so no other rule fires:
   - with `pomerium`: `ZBUI_LOG_LEVEL=verbose`, `ZBUI_COMMAND_MAX_SENDS=0`,
     `ZBUI_METRICS_ENABLED=maybe`, `ZBUI_AUTH_VERIFIER=bogus`;
   - with `jwt-header`: `ZBUI_AUTH_ALGORITHMS=HS256`, `ZBUI_AUTH_ALGORITHMS=none`,
     `ZBUI_AUTH_ALGORITHMS=,`, an audience containing `'`;
   - with `lan-only`: `ZBUI_AUTH_LAN_CIDRS=10.0.0.0/33`, `ZBUI_AUTH_LAN_CIDRS=0.0.0.0/0`,
     `ZBUI_AUTH_LAN_CIDRS=8.8.8.0/24`, `ZBUI_AUTH_LAN_CIDRS=,`.

   Fails today.
6. A `lan-only` `.env` with both variables writes them, and `build_verifier` on `Settings`
   loaded from `data/app.env` gives a `LanOnlyVerifier` with those networks and that email.
   Fails today.
7. `ZBUI_TLS=tunnel` renders Pomerium on `:80` with `insecure_server`, `ZBUI_AUTH_JWKS_URL`
   `http://<domain>/.well-known/pomerium/jwks.json`, no `ZBUI_AUTH_JWKS_CA_FILE`, and
   `ZBUI_PUBLIC_URL` `https://<domain>` (#40). It passes today, so it is shown to fail by
   removing `"tunnel"` from `PLAIN_HTTP_MODES` and running it, then restoring.
8. `pomerium` output is unchanged: the existing proxy-mode test still passes.
9. `Settings` refuses a bad log level, a non-private or unparseable CIDR, an empty CIDR list, a
   disallowed algorithm and an empty algorithm list when built from the environment, so the app
   refuses them at start too. Fails today.
10. Compose reads the `data/app.env` that setup writes for test 1, the `$` and ` #` audience
    included, as the same values: checked once on this host with
    `docker compose config --format json` against a stub service that uses the file as its
    `env_file`, recorded in the PR. Not a unit test: it needs Docker.
11. `.env.example` documents rule 8's variables. `CHANGELOG.md` has a *Fixed* line (#147) and an
    *Added* line (the pass-through settings), which says to run `./zbui build` after upgrading,
    since `./zbui setup` runs the installed image and builds one only when it is missing. The
    sentence in `docs/specs/command-tracking.md` saying `./zbui` and `compose.yaml` pass
    neither command setting is amended to point here. Plan items X1, X2, X4 and E2 point at
    this spec.

### Out of scope

- `ZBUI_MQTT_HOST`, `ZBUI_MQTT_PORT` and `ZBUI_MQTT_USERNAME`. Setup renders the broker's
  password file and ACL for the bundled Mosquitto and the `zbui` user; pointing the app
  elsewhere also needs a `compose.yaml` edit (the `mosquitto` dependency, the password secret),
  so a `.env` route alone would only produce a mismatch. They stay fixed; plan item E2 says so.
- `ZBUI_AUTH_JWKS_CA_FILE` for `jwt-header`. The file would have to sit in `data/certs`, the
  app's only certificate mount, which setup manages for the local CA; and no document in
  `docs/` describes a `jwt-header` setup, with a private CA or without one. Until then the key
  set must come from a publicly trusted `https://` URL.
- Whether `jwt-header` and `lan-only` still start Pomerium, and how a proxy reaches the app in
  those modes. Unchanged here: this change makes the app start, nothing more.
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
- Rule 3's checks are setup's alone. A hand-edited `data/app.env` can still run `jwt-header`
  with no audience or an `http://` key set; setup rewrites that file on every run.
- The key set URL must be `https://` even on a private network: a proxy that serves it only
  over plain HTTP is refused. Relaxing this is a one-line change if a supported proxy needs it.
- Lan-only networks must be private by Python's `is_private`. That refuses `100.64.0.0/10`
  (carrier-grade NAT, also used by Tailscale), which `is_private` does not count as private.
- The algorithm list in rule 6 is RFC 7518's asymmetric algorithms plus `EdDSA` (RFC 8037).
  PyJWT also offers `ES256K` and `ES521`; they are left out until a proxy needs one.
  `pomerium` keeps `ES256` fixed.
- Lists are comma-separated in `.env` because `.env.example` already uses that form for
  `COMPOSE_PROFILES` and `ZBSIM_DEVICES`, and setup reads `ZBUI_LOCAL_CERT_EXTRA_NAMES` that
  way; JSON stays an internal detail of `data/app.env`.
- The checks of rule 6 sit in `Settings` rather than in setup, so the app and setup cannot
  disagree. Setup runs in the app image, so it has the same model.
- Setup's process environment reaches the values (rule 1) but not the model (rule 6). Under
  `./zbui setup` the container has no `ZBUI_*` variables, so the two agree; a host run of
  `zbui setup` with a `ZBUI_*` list variable exported in the shell would otherwise fail inside
  `pydantic-settings` on the comma form.
