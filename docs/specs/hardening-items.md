<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: small hardening items

Status: draft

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
   - A base holding a newline adds ACL lines of the operator's choosing.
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

Setup runs inside the app image as `SENSABLE_UID`, and `cmd_setup` hands `.env` to that user
before it runs setup when it runs as root (`fix_owner`), so the chmod is the file owner's.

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

`plan` refuses, naming `SENSABLE_ZIGBEE2MQTT_BASE_TOPIC`, any base topic that is not one or more
`/`-separated levels of letters, digits, `.`, `_` and `-`, with no level starting with `$`. The
default `zigbee2mqtt` passes. The refusal ends both setup and `--check` with exit 2 before
anything is written, as every other bad key does.

### jwt-header needs an audience in the app too

- **The app:** `build_verifier` raises `ValueError` under `jwt-header` when the audience is
  unset, as it already does for the JWKS URL. A jwt-header deployment configured without
  setup, which would otherwise accept a token minted for another application behind the same
  issuer, fails at start rather than at the first forged request.
- **Setup is unchanged:** it already requires the audience. The issuer stays optional.
- **Pomerium is unchanged:** it already defaults the audience to the public host.
- **env-passthrough.md** gets a note under that Assumptions bullet: this spec moves the
  audience requirement into the app as well.

### JWKS from the Pomerium service, by its Docker name

- **The URL:** under `pomerium` with `SENSABLE_TLS=tunnel` or `proxy`, `render_app` writes
  `SENSABLE_AUTH_JWKS_URL=http://pomerium/.well-known/pomerium/jwks.json`. `pomerium` is the
  Compose service name on the `edge` network: a single-label name no public resolver answers
  for.
- **The Host header:** `build_verifier`, under `pomerium`, has the JWKS client send
  `Host: <public host>`, so Pomerium matches the request to its route for the app.
  - Under `local` and `acme` the URL's host already is the public host, so the header changes
    nothing there.
  - `jwt-header` sends no Host header of its own.

### Swagger UI pinned, with integrity

- **The pin:** `api_docs` asks `get_swagger_ui_html` for `swagger-ui-dist@5.36.0`'s
  `swagger-ui-bundle.js` and `swagger-ui.css`.
- **Integrity:** it adds `integrity="sha384-..."` and `crossorigin="anonymous"` to the `<script>`
  and `<link>` that load them. Each insertion must replace exactly one occurrence, or the route
  raises.
- **The CSP:** `DOCS_CSP` names the two exact file URLs rather than the directory.

## Threat model

- **What crosses:**
  - the JWKS the app fetches from Pomerium: keys that decide every identity;
  - the Swagger UI assets a developer's browser loads from jsdelivr;
  - the base topic and the auth settings an operator writes into `.env`.
- **Who controls it:**
  - Pomerium (ours), but anyone on the network path once the request leaves Docker;
  - jsdelivr and the npm package's publisher;
  - the operator.
- **What must be refused:**
  - a JWKS fetch addressed by the public name over plain HTTP (criterion 7);
  - a Swagger UI asset whose bytes differ from the pinned release, which the browser refuses by
    the integrity hash (criterion 8);
  - a base topic that widens a broker ACL (criterion 5);
  - a jwt-header deployment that would skip the audience check (criterion 6).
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
3. **The token leaves `compose.yaml`'s environment.**
   - `docker compose --profile '*' config` gives `cloudflared` the `cloudflare_tunnel_token`
     secret and `TUNNEL_TOKEN_FILE=/run/secrets/cloudflare_tunnel_token`, and no
     `TUNNEL_TOKEN`.
   - The pinned cloudflared image, given a token file holding a bad token, reports
     `Provided Tunnel token is not valid`. That shows it read the file.
4. **No MQTT password in argv.**
   - The `mosquitto` healthcheck in the composed config contains no `-P`.
   - `./sensable pair` passes the password on `mosquitto_pub`'s stdin, and its argv holds
     neither `-P` nor the password.
   - On the pinned broker image, the healthcheck command exits 0 with the right password and
     non-zero with a wrong one.
   - `make e2e` brings the broker up healthy.
5. **The base topic.**
   - Setup and `--check` refuse each of these base topics, naming the key and writing
     nothing:
     - `#`, `+`, `zb/#`, `a/+/b`
     - a base holding a newline, a space or a NUL
     - `$SYS`, `zb/$x`
     - an empty level (`a//b`), and a leading or trailing `/`
   - `zigbee2mqtt`, `zb`, `home/zigbee` and `z2m.lab_1-a` pass.
6. **jwt-header needs an audience in the app.** `build_verifier` raises under `jwt-header`
   with the audience unset, and builds a verifier with the issuer unset.
7. **JWKS by the service name.**
   - Under `pomerium` with `tunnel` or `proxy`, setup writes
     `SENSABLE_AUTH_JWKS_URL=http://pomerium/.well-known/pomerium/jwks.json`.
   - Under `local` or `acme` the URL is unchanged.
   - The pomerium verifier's key fetch sends `Host: <public host>`, shown against a local HTTP
     server.
   - `make e2e-proxy` signs in through Pomerium in proxy mode.
8. **Swagger UI.**
   - The docs page loads `swagger-ui-dist@5.36.0`'s two files, each with an `integrity` and
     `crossorigin="anonymous"` attribute.
   - Its CSP names those two URLs and not the `@5/` directory.
   - A headless browser renders Swagger UI from the page (the hashes match the CDN's bytes).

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
  JWKS URL in `app/tests/test_setup.py`, and the `swagger-ui-dist@5/` CSP in
  `test_api_docs_in_dev` (`app/tests/test_api.py`).
