<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: lan-only as a stack mode bounded by its bind address, and a demo that needs no sign-in

Status: implemented (PR #271)

Amended by [secrets-as-files.md](secrets-as-files.md): `secrets/pomerium.env` is gone;
Pomerium reads its secrets from files, and `data/pomerium.env` holds only their hash.

Amended by [jwt-header-pomerium.md](jwt-header-pomerium.md): `jwt-header` no longer leaves an
earlier Pomerium config running; setup renders one with public routes for it too.

Issues: [#248](https://github.com/sjlxndr/sensable/issues/248) (lan-only trusts every request that
reaches the stack), [#247](https://github.com/sjlxndr/sensable/issues/247) (a demo that needs no
sign-in provider), [#262](https://github.com/sjlxndr/sensable/issues/262) (quick start fixes).

## Requirement

The owner decided (2026-12-10):

- lan-only becomes a real mode of the Compose stack. Pomerium stays in front, with no sign-in, and
  setup refuses lan-only unless TLS is `local` and the published ports are bound to a loopback or
  private address. The documentation says plainly that whoever can reach that address is the admin.
- #247 and #262 ship on the same branch, since all three change the first-run path.

## Current behavior

- `LanOnlyVerifier` (`app/src/sensable/auth/__init__.py`) admits a request as the admin when
  `request.client.host` is in `auth_lan_cidrs`. The defaults (`Settings.auth_lan_cidrs`,
  `app/src/sensable/config.py`) include `172.16.0.0/12`.
- In the stack, the app publishes no port. Every request reaches it from the `ingress` container,
  whose address on a Docker bridge is in that range, so the check passes for every caller.
- Under lan-only, setup writes no Pomerium config: `render_pomerium` runs only for `pomerium`
  (`run` in `app/src/sensable/setup.py`), `pomerium_base` returns only the verifier, and
  `pomerium.run` exits at once when the verifier is not `pomerium`.
  - On a fresh install the pinned Pomerium image then exits with a fatal error (checked on
    `pomerium/pomerium:nonroot-v0.34.2` with no `config.yaml`). The stack has no entry point,
    except from the containers on the `edge` network, each of which the app treats as the admin.
  - After a switch from `pomerium`, the earlier config stays in place. Its users sign in through
    the IdP as before, and each one becomes the admin.
- `build_plan` refuses no TLS mode, bind address, profile or overlay for lan-only.
- lan-only works as documented only under `sensable serve` on the host (CONTRIBUTING), where the
  peer address is the browser's own.
- Quick start (#262): README's `git clone <this repo>`; `TZ=America/Chicago` in `.env.example`
  and `timezone: America/Chicago` in `config/sensable.example.yaml`; `.env.example` says
  `./sensable setup && ./sensable up`, while README says `./sensable up`, which runs setup.
- Demo (#247): under the default verifier, setup requires `SENSABLE_IDP_CLIENT_ID` and
  `SENSABLE_IDP_CLIENT_SECRET`, and Google refuses `*.localhost` redirect URIs, so a stranger
  cannot sign in to the simulator demo.

## Design

### Setup refuses lan-only anywhere it could be reached from the Internet

Under `SENSABLE_AUTH_VERIFIER=lan-only`, `build_plan` adds an error, so `setup`, `check` and `up`
refuse, when:

1. `SENSABLE_TLS` is not `local`. `acme`, `tunnel` and `proxy` each exist to take traffic from
   the Internet.
2. `SENSABLE_HTTPS_BIND` or `SENSABLE_HTTP_BIND` is unset in `.env`, since Compose then publishes
   on `0.0.0.0`, or is not an IP address literal, or is an address that is unspecified (`0.0.0.0`,
   `::`) or not private by Python's `ipaddress` `is_private` (loopback counts as private).
3. `COMPOSE_PROFILES` holds `tunnel` or `*` (either starts `cloudflared`, which can carry Internet
   traffic to Pomerium whatever `SENSABLE_TLS` says), or `COMPOSE_FILE` names `compose.proxy.yaml`
   (it puts Pomerium on a network shared with a reverse proxy).

Each error names the setting and says why: lan-only has no sign-in.

### `SENSABLE_AUTH_LAN_CIDRS` is no longer a setting in `.env`

4. Setup stops accepting `SENSABLE_AUTH_LAN_CIDRS` (it is removed from the app settings setup
   passes through), so `.env` holding it fails as any unknown key does. In the stack the app sees
   only the ingress, so the list cannot narrow who is admitted; a list without the ingress's
   network would only lock everyone out. The app setting itself stays, for `sensable serve`.
   `SENSABLE_AUTH_LAN_EMAIL` is unchanged.

### Pomerium fronts lan-only with no sign-in

5. Under lan-only, `render_pomerium` runs as it does for `pomerium`, replacing whatever config an
   earlier verifier left. `pomerium_base` for lan-only carries the verifier, the domain, the TLS
   mode and the transports' routes (no users, no IdP), and `config_text` builds lan-only's config
   from it when the base's verifier is `lan-only`, ignoring any users list. The config has:
   - TLS as under `SENSABLE_TLS=local` today: `:443`, a redirect on `:80`, the local CA's
     certificate.
   - The app's routes as today (the app domain to `http://ingress:8000`, `/api/v1/events` with no
     timeouts), each with `allow_public_unauthenticated_access` and no policy.
   - Each enabled transport's routes, public in the same way.
   - No `authenticate_service_url`, `idp_*` or identity headers.
6. `secrets/pomerium.env` is written as it is for `pomerium`: the shared and cookie secrets, and
   an empty `IDP_CLIENT_SECRET`.
7. `pomerium-render` is unchanged: under lan-only it exits 0 without rendering (and so runs no
   health check), so setup's config stands. A later switch back to `pomerium` is rendered by setup and the renderer as today.
8. The app is unchanged. `LanOnlyVerifier` keeps checking the peer, which in the stack is the
   ingress, inside the default networks.

### What lan-only trusts, stated where an operator reads it

9. Whoever can reach `SENSABLE_HTTPS_BIND` or `SENSABLE_HTTP_BIND` is the admin, and so is any
   container on the stack's `edge` network. This is stated in `.env.example`, `SECURITY.md`,
   `docs/exposure.md` and a new ADR, ADR-0033.

### The demo (#247)

10. README's quick start gets a "Try it first, without a sign-in provider" block. On a fresh
    clone:

    ```bash
    cp .env.example .env
    cp config/sensable.example.yaml config/sensable.yaml
    cat >> .env <<'EOF'
    SENSABLE_AUTH_VERIFIER=lan-only
    SENSABLE_HTTPS_BIND=127.0.0.1
    SENSABLE_HTTP_BIND=127.0.0.1
    EOF
    ./sensable up
    ```

    Then open `https://sensable.localhost`, after trusting `data/certs/ca.crt` as
    `docs/local-tls.md` says. Setup's `parse_env` and Compose both take the last value of a key
    repeated in `.env` (checked with `docker compose config`), so the appended lines win.
    `COMPOSE_PROFILES=dev` is already the default in `.env.example`.

### Quick start fixes (#262)

11. README's clone line uses `https://github.com/sjlxndr/sensable.git`.
12. `.env.example` sets `TZ=UTC` and `config/sensable.example.yaml` sets `timezone: UTC`, each with
    a zone name shown as an example in its comment.
13. `.env.example`'s header says `./sensable up`, which runs setup, as README does.

## Threat model

- **What crosses the boundary:** HTTP requests from anyone who can reach the published ports, and
  from the containers on the `edge` network. Under lan-only nothing authenticates them: the network
  position is the only control, and the operator chooses it through the bind addresses.
- **Who controls it:** anyone on the host or on the LAN the bind address belongs to.
- **What must be refused**, each an acceptance criterion with its own test:
  - lan-only with a TLS mode built for the Internet (`acme`, `tunnel`, `proxy`). (criterion 1)
  - lan-only published on all addresses, on a public address, or on a name rather than an
    address. (criterion 2)
  - lan-only with `cloudflared` running or the proxy overlay loaded. (criterion 3)
  - A sign-in config left by an earlier verifier fronting lan-only, which would make every
    signed-in user the admin. (criterion 5)
  - A network list in `.env` that suggests a narrowing the stack cannot enforce. (criterion 4)
- **Accepted residual risk:**
  - A private bind address that the operator's router forwards from the Internet. Setup cannot see
    the router; the documentation says lan-only must never be forwarded.
  - A compromised container on `edge` (`zigbee2mqtt`) is the admin. Under lan-only that container
    already controls the Zigbee network the app reports on.
  - Setup reads `.env` alone, while Compose, and `./sensable`'s `use_profiles` for
    `COMPOSE_PROFILES`, let a value exported in the shell win over `.env`. An operator who exports
    `SENSABLE_HTTPS_BIND`, `SENSABLE_HTTP_BIND` or `COMPOSE_PROFILES` bypasses the refusals. The
    documentation says to set them in `.env` only.
  - A port published on `127.0.0.1` is reachable from other hosts on the same network segment on
    Docker Engine before 28.0, and on 28.2.0 to 28.3.2 after a firewalld reload (moby/moby#45610,
    CVE-2025-54388, fixed in 28.3.3; from their published descriptions, not reproduced here). The
    documentation names Docker Engine 28.3.3 or later for lan-only.
  - An operator's own Compose overlay (`compose.override.yaml`, which Compose loads when
    `COMPOSE_FILE` is unset, or another file in `COMPOSE_FILE`) can publish anything. It is the
    operator's configuration, as `.env` is.
  - The Zigbee2MQTT frontend's own port (`SENSABLE_ZIGBEE2MQTT_FRONTEND_BIND`) is unchanged. It
    reaches Zigbee2MQTT, which asks for its own token, not Sensable.
- The local suite (`.github/local-suite`, attested before each merge; there is no pull request
  CI) runs dependency and secret scanning: `pip-audit`, `npm audit` and gitleaks. No finding.

## In scope (acceptance criteria)

1. Setup refuses lan-only with `SENSABLE_TLS` set to `acme`, `tunnel` or `proxy`, naming
   `SENSABLE_TLS`.
2. Setup refuses lan-only when either of `SENSABLE_HTTPS_BIND` and `SENSABLE_HTTP_BIND` is unset,
   `0.0.0.0`, `::`, `8.8.8.8` or `sensable.example`, naming the setting. It accepts `127.0.0.1` and
   `192.168.1.10` for both.
3. Setup refuses lan-only with `tunnel` or `*` in `COMPOSE_PROFILES`, and with
   `compose.proxy.yaml` in `COMPOSE_FILE`.
4. `SENSABLE_AUTH_LAN_CIDRS` in `.env` is refused as not a setting. `SENSABLE_AUTH_LAN_EMAIL` still
   reaches `LanOnlyVerifier`.
5. Setup under lan-only writes `data/pomerium/config.yaml` with every route public, routes to
   `http://ingress:8000` and to each enabled transport's target, the local certificate, and no
   `authenticate_service_url` or `idp_provider`. Run after a `pomerium` setup, it replaces that
   config.
6. The Pomerium image `compose.yaml` pins starts with the rendered lan-only config, and a request
   with no cookie reaches the upstream (`tests/ci`, real Docker).
7. The config rendered for `pomerium` is unchanged (the existing tests of `config_text` pass as
   they are).
8. The demo block in README, run on a fresh clone, reaches a dashboard with simulator devices, and
   its API answers. A stack running under `pomerium` and switched to lan-only by `./sensable up`
   then serves the app with no sign-in. Both checked by hand against a running stack, with what
   was checked recorded in the PR.
9. #262's three fixes are made, and README, `.env.example`, `SECURITY.md`, `docs/exposure.md`,
   ADR-0033 and `CHANGELOG.md` describe lan-only as above, including the residual risks the
   operator controls (shell overrides, Docker Engine 28.3.3 or later, never forwarding the port).
   `docs/specs/https-port.md` and `docs/specs/blue-green-standup.md`, which describe lan-only
   without Pomerium, carry a note that this spec amends them.

Existing tests that change: in `app/tests/test_setup.py`, `LAN_ENV` gains loopback bind addresses;
the `SENSABLE_AUTH_LAN_CIDRS` cases (the other-verifier row and the invalid-network rows) become
one "is not a setting" case, and `test_lan_only_settings_reach_the_verifier` keeps only the email;
`test_another_verifiers_base_names_only_the_verifier` covers `jwt-header` alone, and a new test
pins lan-only's base. `LIST_SETTINGS` loses `SENSABLE_AUTH_LAN_CIDRS`.

## Out of scope

- `jwt-header` also leaves an earlier Pomerium config running. That is a separate defect,
  [#270](https://github.com/sjlxndr/sensable/issues/270).
- Bind addresses outside Python's private ranges, such as Tailscale's `100.64.0.0/10`; they are
  refused, as the network list already refuses them.
- Changing `LanOnlyVerifier` or the app's default networks.
- TLS other than the local CA for a LAN deployment, such as ACME with a DNS challenge.
- Making the demo the default in `.env.example`.

## Deferred

None.

## Assumptions

- The bind check accepts IPv4 and IPv6 literals alike, unbracketed, as Compose's port syntax
  takes them (Compose 2.40.3 accepts `::1` and `fc00::1`). A bracketed literal is refused as not
  an address, and a scoped one (`fe80::1%eth0`), which `ipaddress` accepts, is left to Compose to
  refuse.
- `is_private` also covers documentation, reserved and link-local ranges (`192.0.2.0/24`,
  `240.0.0.0/4`, `169.254.0.0/16`). Binding to one needs the host to hold that address, which is
  the operator's choice; the check exists to refuse all-addresses and public binds.
- Transport routes (the Zigbee2MQTT frontend's optional route) are public under lan-only, as the
  app is: every caller is the admin there, and the routes are admin-only under `pomerium`.
- The README demo appends to `.env` rather than editing it in place, because both readers take
  the last value of a repeated key.
- The demo is checked by hand rather than by a new e2e run. The e2e harness is built around the
  mock IdP, and criterion 6 covers the new Pomerium config on the real image.
- `SENSABLE_AUTH_LAN_CIDRS` leaving `.env` supersedes its row in the pass-through table of
  `docs/specs/env-passthrough.md` (rule 1); a note at the top of that spec says so.
