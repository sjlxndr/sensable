<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: small hardening items

Status: implemented (PR #297)

Issue: [#265](https://github.com/sjlxndr/sensable/issues/265).

## Requirement

Seven small fixes from the pre-release review. Each closes a way that a secret leaks, or that a
value an operator or a third party controls gets more trust than it should.

The owner decided (2026-12-13) that the jwt-header item keeps the issuer optional, as
[env-passthrough.md](env-passthrough.md) rule 3 decided: the key set pins the signer, and the
audience is what separates this application from others behind the same issuer. What the item
fixes is the audience: the app itself refuses to run jwt-header without one.

## Current behavior

1. **`.env` permissions.** `.env` holds the IdP client secret and the tunnel token. The README
   has the operator create it with `cp .env.example .env`, which leaves it 0644, and neither
   `./sensable setup` nor `setup --check` looks at its mode.
2. **Tunnel token.** The `cloudflared` service in `compose.yaml` takes the token as
   `TUNNEL_TOKEN: ${SENSABLE_CLOUDFLARE_TUNNEL_TOKEN:-}`, so `docker inspect` and
   `docker compose config` show it.
3. **MQTT passwords on the command line.**
   - The `mosquitto` healthcheck runs `mosquitto_sub ... -P "$(cat /run/secrets/mqtt_healthcheck)"`.
   - `cmd_pair` in `sensable` runs `mosquitto_pub ... -P "$pw"` through `docker compose exec`.
   - Either way the password sits in a process's argv, which any user on the host can read in
     `ps`.
4. **Zigbee2MQTT base topic.** `plan` in `app/src/sensable/transports/zigbee2mqtt/setup.py`
   puts `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC` into the broker's ACL lines (`topic readwrite
   {base}/#` and the rest) with no check beyond the quote and backslash rules every setting
   has.
   - A base of `#` or `+` widens the `sensable` and `zigbee2mqtt` users to every topic.
   - An empty base (`SENSABLE_ZIGBEE2MQTT_BASE_TOPIC=` gives `""`; the default applies only
     when the key is absent) gives `topic readwrite /#`.
5. **jwt-header audience.**
   - Setup requires `SENSABLE_AUTH_JWKS_URL` and `SENSABLE_AUTH_AUDIENCE` under
     `SENSABLE_AUTH_VERIFIER=jwt-header`.
   - `JwtHeaderVerifier` skips the audience check when the audience is unset (`verify_aud`).
   - `build_verifier` refuses only a missing JWKS URL, so a `data/app.env` written by hand runs
     jwt-header with no audience check (env-passthrough.md, Assumptions: "Rule 3's checks are
     setup's alone").
6. **JWKS over plain HTTP.**
   - Under `SENSABLE_TLS=tunnel` or `proxy`, `render_app` in `app/src/sensable/setup.py` writes
     `SENSABLE_AUTH_JWKS_URL=http://<domain>/.well-known/pomerium/jwks.json`.
   - That name reaches Pomerium only through the `edge` network alias `compose.yaml` gives the
     `pomerium` service. When the alias is not there (Pomerium stopped or recreating), Docker's
     DNS forwards the name to the host's resolvers.
   - The app would then fetch its signing keys over plain HTTP from the public Internet.
     Whoever answers that request can mint identities the app accepts.
7. **Swagger UI.**
   - `api_docs` in `app/src/sensable/api/app.py` (on only with `api_docs_enabled`, for
     development) serves FastAPI's Swagger UI page.
   - That page loads `swagger-ui-bundle.js` and `swagger-ui.css` from jsdelivr at the floating
     `swagger-ui-dist@5`, with no integrity hash.
   - `DOCS_CSP` in `app/src/sensable/api/security.py` allows that whole directory.

## Design

### `.env` permissions

`run` in `app/src/sensable/setup.py` looks at `.env`'s mode before anything else:
- **Group or other bits set, under setup:** it sets the mode to 0600 and prints
  `tightened .env to 0600: it holds secrets`.
- **Group or other bits set, under `--check`:** it changes nothing and prints a warning to
  stderr naming the mode and `chmod 600 .env`. The exit status stays what the rest of the check
  makes it.
- **Already private:** nothing is printed.

Setup runs inside the app image as `SENSABLE_UID`, which `sensable` sets to the invoking user
(the real user under `sudo`), and `cmd_setup` hands `.env` to that user before it runs setup
when it runs as root (`fix_owner`), so the chmod is the file owner's. `.env` is single-owner:
a `.env` owned by another user makes the chmod raise `PermissionError`, whose message names
the path, and setup stops there. A missing `.env` is left alone, as `parse_env` leaves it.

### Tunnel token as a file

- **Setup writes the file.** `render_app` writes `secrets/cloudflare_tunnel_token.txt` with
  mode 0600 on every run:
  - the token from `SENSABLE_CLOUDFLARE_TUNNEL_TOKEN`, under `SENSABLE_TLS=tunnel`;
  - empty otherwise. Compose requires every declared secret's file to exist, and an empty file
    replaces a token left by an earlier tunnel setup.
- **The `compose.yaml` changes:**
  - declare a `cloudflare_tunnel_token` secret from that file;
  - give it to `cloudflared`;
  - replace `TUNNEL_TOKEN` with `TUNNEL_TOKEN_FILE: /run/secrets/cloudflare_tunnel_token`.
    The pinned cloudflared reads the token from that file
    (`cloudflared tunnel run --help`: `--token-file [$TUNNEL_TOKEN_FILE]`).
- **A changed token recreates cloudflared.** `docker compose up -d` does not see a secret
  file's content, and `write` replaces the file by rename, so a running cloudflared would keep
  the old token. It does see an `env_file`'s content. (`docker compose config --hash` prints a
  hash that sees neither, so it is not the check.) Setup writes `data/cloudflared.env` holding
  `SENSABLE_INPUTS_SHA256` over the token file, as it does for Mosquitto (`MOSQUITTO_INPUTS`,
  `data/mosquitto.env`), and `cloudflared` reads it as an optional `env_file`. A new token
  changes the hash, so `./sensable up` recreates cloudflared.
- **The operator's `.env` setting is unchanged.**

### MQTT credentials through an options file

The Mosquitto clients read options from a file named by `-o`, one option per line, and
`-o /dev/stdin` reads them from stdin. The broker image's `sh` has `printf` built in, so writing
the options starts no process that carries the password.
- **Healthcheck:** it becomes
  `printf -- '-u healthcheck\n-P %s\n' "$(cat /run/secrets/mqtt_healthcheck)" | mosquitto_sub -h 127.0.0.1 -o /dev/stdin -t '$SYS/broker/uptime' -C 1 -W 5`.
  `cat`'s argv holds only the path.
- **`cmd_pair`:** it pipes the same two lines, with the `zigbee2mqtt` user and password, from
  bash's builtin `printf` into `docker compose exec -T mosquitto mosquitto_pub -h 127.0.0.1 -o /dev/stdin ...`.

### Zigbee2MQTT base topic

`plan` refuses, naming `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC`, any base topic that does not fully
match (`re.fullmatch`) one or more `/`-separated levels of ASCII letters, digits, `.`, `_` and
`-`. A level may not start with `$`. The default `zigbee2mqtt` passes. The refusal ends both
setup and `--check` with exit 2 before anything is written, as every other bad key does.

### jwt-header needs an audience in the app too

- **The app:** `build_verifier` raises `ValueError` under `jwt-header` when the audience is
  unset or empty (`not s.auth_audience`), as it already does for the JWKS URL. A jwt-header
  deployment configured without setup, which would otherwise accept a token minted for another
  application behind the same issuer, fails at start rather than at the first forged request.
- **Setup is unchanged:** it already requires the audience. The issuer stays optional.
- **Pomerium is unchanged:** it already defaults the audience to the public host.
- **env-passthrough.md** gets a note under that Assumptions bullet: this spec moves the
  audience requirement into the app as well.

### JWKS from the Pomerium service, by its Docker name

- **The URL:** under `pomerium` with `SENSABLE_TLS=tunnel` or `proxy`, `render_app` writes
  `SENSABLE_AUTH_JWKS_URL=http://pomerium/.well-known/pomerium/jwks.json`. `pomerium` is the
  Compose service name on the `edge` network: a single-label name public DNS does not answer
  for. The pinned Pomerium serves its JWKS whatever the request's Host, so the app needs no
  change.
- **[proxy-tls.md](proxy-tls.md)** gets a note on its JWKS URL bullet: this spec moves the
  fetch from the domain alias to the service name.

### Swagger UI pinned, with integrity

- **The pin:** `api_docs` asks `get_swagger_ui_html` for `swagger-ui-dist@5.36.0`'s
  `swagger-ui-bundle.js` and `swagger-ui.css`.
- **Integrity:** it adds `integrity="sha384-..."` and `crossorigin="anonymous"` to the `<script>`
  and `<link>` that load them. Each insertion must replace exactly one occurrence, or the route
  raises.
- **The CSP:** `DOCS_CSP` names the two exact file URLs rather than the directory.
- **The hashes**, the base64 SHA-384 of each file as jsdelivr served it on 2026-12-13
  (`curl -fsSL <url> | openssl dgst -sha384 -binary | openssl base64 -A`):
  - `swagger-ui-bundle.js`: `fUpRgC19yPykTqzdrUbdAg8NTiu16NEKf9U12J+IJWCg8/1mEI8f2+PEIz60Wyd+`
  - `swagger-ui.css`: `z/AtSaOHGn5MJ5auAHXUypohywlIWLBZo1jeGmhdpVIbCnFhxAH92cwdV41oyINc`

## Threat model

- **What crosses:**
  - the JWKS the app fetches from Pomerium: keys that decide every identity;
  - the Swagger UI assets a developer's browser loads from jsdelivr;
  - the base topic and the auth settings an operator writes into `.env`;
  - secrets that other users of the host can read: `.env`, the tunnel token in
    `docker inspect`, MQTT passwords in `ps`.
- **Who controls it:**
  - Pomerium (ours), but anyone on the network path once the request leaves Docker;
  - jsdelivr and the npm package's publisher;
  - the operator;
  - any user of the host, or any reader of `docker inspect`.
- **What must be refused:**
  - a JWKS fetch addressed by a name public DNS answers (criterion 7). This is a change of
    address, not a refusal in code: a hand-edited `data/app.env` can still name any URL
    (env-passthrough.md, Assumptions);
  - a Swagger UI asset whose bytes differ from the pinned release, which the browser refuses by
    the integrity hash (criterion 8);
  - a base topic that widens a broker ACL (criterion 5);
  - a jwt-header deployment that would skip the audience check (criterion 6).
- **What must not leak:** `.env` to other users (criterion 1), the tunnel token to
  `docker inspect` (criteria 2 and 3), MQTT passwords to `ps` (criterion 4).
- **Scanning:** the local suite already runs `pip-audit`, `npm audit` and gitleaks on every
  non-docs head (AGENTS.md, Dependencies).

## In scope (acceptance criteria)

1. **`.env` mode.**
   - Setup run on a `.env` with mode 0644 leaves it 0600 and prints the tightening line.
   - `--check` on the same file leaves it 0644, warns on stderr naming `chmod 600 .env`, and
     exits 0 when nothing else is wrong.
   - Setup on a 0600 `.env` prints no such line.
2. **The tunnel token is a file.**
   - Setup under `tunnel` writes the token to `secrets/cloudflare_tunnel_token.txt`, mode 0600.
   - Setup under any other mode writes it empty, replacing an earlier token.
   - Setup writes `data/cloudflared.env`, and its `SENSABLE_INPUTS_SHA256` changes when the
     token does.
3. **The token leaves `compose.yaml`'s environment.**
   - `docker compose --profile '*' config` gives `cloudflared` the `cloudflare_tunnel_token`
     secret and `TUNNEL_TOKEN_FILE=/run/secrets/cloudflare_tunnel_token`, and no environment
     key named exactly `TUNNEL_TOKEN`.
   - On real Docker, as a throwaway project, `up -d --no-deps cloudflared` run again after a
     change to the token file alone keeps the same container, and after a change to
     `data/cloudflared.env` recreates it.
   - The pinned cloudflared image, given a token file holding a bad token and no
     `TUNNEL_TOKEN`, reports `Provided Tunnel token is not valid`. That shows it read the file.
4. **No MQTT password in argv.**
   - The test reads the `mosquitto` healthcheck from `docker compose config --format json`,
     turns `$$` back into `$`, and runs it with `sh -c` on the pinned
     `eclipse-mosquitto:2.1.4-alpine` image against a broker holding a `healthcheck` user. It
     exits 0 with the right password in `/run/secrets/mqtt_healthcheck` and non-zero with a
     wrong one.
   - In that command, nothing outside the `printf` builtin's format names `-P`, and no word
     of `mosquitto_sub`'s command line holds the password.
   - `./sensable pair` passes `-u zigbee2mqtt` and `-P <password>` on `mosquitto_pub`'s stdin,
     and the argv `docker` receives holds neither `-P` nor the password. The fake `docker` in
     `tests/ci/test_sensable.py` (`FAKE_DOCKER`) and in `app/tests/test_cli.py` (`RECORDING`)
     are extended to drain and record the stdin of a `mosquitto_pub` call.
   - `make e2e` brings the broker up healthy.
5. **The base topic.**
   - Setup and `--check` refuse each of these base topics, naming the key and writing
     nothing:
     - `#`, `+`, `zb/#`, `a/+/b`
     - the empty value, a single space, and a base holding a space (`z b`)
     - non-ASCII letters (`zigbée`)
     - `$SYS`, `zb/$x`
     - an empty level (`a//b`), and a leading or trailing `/`
   - `zigbee2mqtt`, `zb`, `home/zigbee` and `z2m.lab_1-a` pass.
6. **jwt-header needs an audience in the app.** `build_verifier` raises under `jwt-header`
   with the audience unset or empty, and builds a verifier with the issuer unset.
7. **JWKS by the service name.**
   - Under `pomerium` with `tunnel` or `proxy`, setup writes
     `SENSABLE_AUTH_JWKS_URL=http://pomerium/.well-known/pomerium/jwks.json`.
   - Under `local` or `acme` the URL is unchanged.
   - `make e2e-proxy` signs in through Pomerium in proxy mode, which fetches the keys from
     that URL.
8. **Swagger UI.**
   - The docs page loads `swagger-ui-dist@5.36.0`'s two files, each with the `integrity`
     value the Design records and `crossorigin="anonymous"`.
   - Its CSP names those two URLs and not the `@5/` directory.
   - A manual check, needing the Internet: `sensable serve` with
     `SENSABLE_API_DOCS_ENABLED=true`, and the page opened in headless Chromium through
     Playwright from `.venv`, renders Swagger UI with no console error. That shows the hashes
     match the CDN's bytes. The browser's refusal of a changed file is its own behavior and is
     not tested here.

## Out of scope

- #270 (Pomerium's state under `jwt-header`): its own branch, per the owner's decision of
  2026-12-13.
- The JWKS fetch under `local` and `acme`. It is over HTTPS to the public name, so a request
  that left Docker would still need a certificate for that name.
- Swagger UI's inline start script, which still needs `'unsafe-inline'`.
- `.env` files that `./sensable restore` puts back. They keep the mode they were backed up with.

## Deferred

- Other secrets that reach a container through `env_file` show in `docker inspect`:
  - the Postgres password inside `SENSABLE_DATABASE_URL` in `data/app.env`;
  - the IdP client secret and the Pomerium shared and cookie secrets in
    `secrets/pomerium.env`.

  These are the same exposure as the tunnel token, but each needs its consumer to read a file.
  Filed as [#296](https://github.com/sjlxndr/sensable/issues/296).
  Done in [secrets-as-files.md](secrets-as-files.md).

## Assumptions

- `.env` is tightened by setup's Python, not by the `sensable` script, so the app's setup tests
  cover it and `--check` can warn without writing.
- The Swagger UI pin is 5.36.0, the latest `swagger-ui-dist` 5.x on 2026-12-13. Its SRI hashes
  were taken from the files jsdelivr served that day.
- The base topic's allowed characters are an allowlist, not a denylist of MQTT wildcards. `.`
  is allowed because it is harmless in a topic and an ACL line.
- The issue's line references are stale; this spec cites symbols.
- The healthcheck keeps its `>/dev/null`. In `compose.yaml` the command sits in a double-quoted
  YAML string under `CMD-SHELL`, so its `\n`, `$SYS` and `$(...)` are escaped there as the
  current command's are.
- Existing tests that pin the behavior this changes are updated with it: the tunnel and proxy
  JWKS URL in `app/tests/test_setup.py`, the `swagger-ui-dist@5/` CSP in
  `test_api_docs_in_dev` (`app/tests/test_api.py`), the `-u zigbee2mqtt -P pw` assertion
  in `test_pair_publishes_under_the_base_topic_setup_wrote` (`app/tests/test_cli.py`), and
  `test_pair_uses_the_app_env_base_topic` (`tests/ci/test_sensable.py`).
- `pomerium` is out of public DNS's reach, but when the service is gone Docker forwards the
  name to the host's resolvers, where a search domain or a LAN resolver could still answer it.
  That residue depends on the host's resolver and is accepted.
- The two older specs whose JWKS URL this changes, [env-passthrough.md](env-passthrough.md)
  (criterion 7) and [proxy-tls.md](proxy-tls.md), carry a note pointing here.
- A newline in the base topic can reach `plan` only from the process environment, which is
  the operator's own; the allowlist refuses it with everything else and it gets no case of its
  own.
- The spec has no audience section: it is a stage of the code ladder, not a standalone
  document, as the other specs here are.
- `CHANGELOG.md` gets Changed and Security entries under Unreleased.
