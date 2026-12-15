<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: Pomerium fronts jwt-header with public routes, and the header must be the proxy's own

Status: implemented (PR #325) (issue #270)

Amends [lan-only-stack.md](lan-only-stack.md) (its Out of scope item on `jwt-header`),
[env-passthrough.md](env-passthrough.md) (its Out of scope item on whether `jwt-header` starts
Pomerium), [https-port.md](https-port.md) (setup now renders Pomerium routes under `jwt-header`
too, and the operator's proxy sits in front of Pomerium) and
[secrets-as-files.md](secrets-as-files.md) (Behavior 3 and criterion 3: under `jwt-header` the
shared and cookie secrets are generated, as under the other verifiers).

## Requirements as stated by the owner

* Issue [#270](https://github.com/sjlxndr/sensable/issues/270), done when: "Setup under
  `jwt-header` leaves Pomerium in a defined state (not started, or a config the spec names), and a
  test shows a `pomerium` → `jwt-header` switch does not keep the earlier config serving."
* Asked whether Pomerium should stay in front of `jwt-header` with every route public, as it does
  for lan-only, or not run at all, the owner chose **public pass-through** (2026-12-15).

## Audience

Whoever implements or reviews #270, and the gate reviewer. An operator running another
identity-aware proxy (Cloudflare Access is the example `.env.example` gives) reads the result in
`docs/exposure.md`, `.env.example` and the CHANGELOG.

Conflicts among the stated constraints, and how this spec settles each:

* **Public routes against a proxy that is supposed to be the only way in.** Compose publishes
  Pomerium's ports in every TLS mode but `proxy`, so wherever the bind address is one the
  operator's proxy does not guard, a client that skips that proxy reaches Pomerium directly. The
  app checks the token on every route in `app/src/sensable/api/routes.py`, but not on `/metrics`,
  the web app's files, the health routes or the API's description (readme-presentation.md,
  claim 6). Settled: Pomerium refuses `/metrics` under `jwt-header`; the rest carries no site data
  and stays public, as it is under lan-only.
* **The app's default header against Pomerium in front.** `auth_jwt_header` defaults to
  `X-Pomerium-Jwt-Assertion`, and the pinned Pomerium image removes that header from every request
  it passes on, in any letter case. Other headers, other `X-Pomerium-*` names among them, pass
  through. Settled: setup refuses `jwt-header` unless `SENSABLE_AUTH_JWT_HEADER` names another
  header.
* **lan-only's renderer against transport routes.** Under lan-only every transport route is
  public. A transport's frontend cannot check the operator's token, so under `jwt-header` it would
  be open to anyone reaching Pomerium. Settled: no transport route under `jwt-header`.

What was checked on `pomerium/pomerium:nonroot-v0.34.2` (2026-12-15), with a stand-in upstream
that echoes what it receives: the header behavior above; a route whose policy denies every request
loads with no authenticate service or IdP and answers 403; Pomerium normalizes the path before it
matches a route (`//metrics`, `/%6Detrics`, `/./metrics` and `/x/../metrics` all match `/metrics`);
an exact `path: /metrics` leaves `/metrics/` and `/metrics;x` to the next route; a host with no
route gets 404.

## Current behavior

* `run` in `app/src/sensable/setup.py` calls `render_pomerium` only for `pomerium` and lan-only,
  and `pomerium_base` returns only `{"verifier": "jwt-header"}`.
* On a fresh install Pomerium has no `config.yaml` and exits with a fatal error. After a switch
  from `pomerium`, the earlier config keeps serving, sign-in through the old IdP included.
* `render_pomerium_secrets` writes the shared and cookie secrets empty under `jwt-header` when
  they are missing and keeps any existing value.
* `pomerium.run`, the renderer, exits at once for any verifier but `pomerium`. That stays.

## Behaviors

1. **Setup renders Pomerium's config under `jwt-header`.** `run` calls `render_pomerium` for every
   verifier. Under `jwt-header`, `pomerium_base` returns the verifier, the domain, the TLS mode and
   the ACME email (`_listen` reads it under `acme`), and `render_pomerium` reads no users list. The
   config replaces whatever an earlier verifier left, so a switch from `pomerium` leaves no
   `authenticate_service_url`, `idp_provider` or user policy behind.
2. **The config.** `pomerium.config_text` for `jwt-header` renders, in this order:
   * `prefix: /metrics` on the app's domain, with the policy `[{deny: {or: [{accept: true}]}}]`
     (the form checked on the image), so Pomerium answers 403 and passes nothing on;
   * `/api/v1/events` to the ingress with no request or idle timeout, public, as lan-only has it;
   * every other path on the app's domain to the ingress, public;
   * no transport route;
   * where Pomerium listens, for the TLS mode, as for the other verifiers (`_listen`).

   No route sets `pass_identity_headers`, and no IdP or authenticate setting is written.
3. **Requests pass through.** Pomerium passes the operator's header to the app unchanged, so the
   `jwt-header` verifier checks it as today.
4. **The header must be the operator's.** Setup refuses `jwt-header`, exit 2, when
   `SENSABLE_AUTH_JWT_HEADER` is unset, empty, or `X-Pomerium-Jwt-Assertion` in any letter case,
   with the message "SENSABLE_AUTH_JWT_HEADER must name your proxy's header for
   SENSABLE_AUTH_VERIFIER=jwt-header: Pomerium removes X-Pomerium-Jwt-Assertion".
5. **Secrets.** Under `jwt-header` the shared and cookie secrets are generated as under the other
   verifiers: kept when present and non-empty, generated when missing or empty. The IdP client
   secret file stays empty.
6. **Docs.**
   * `docs/exposure.md` gains a section on `jwt-header`: Pomerium stays in front with public routes
     and refuses `/metrics`; the app checks the operator's token on its API; the web app's files,
     health routes, the API's description and Pomerium's own endpoints are public; the operator's
     proxy must send the original `Host` and its token header; and where Pomerium's ports are
     published on an address the proxy does not guard, anyone can reach those public routes. Option
     A's "Unauthenticated requests never reach the app" is qualified to the `pomerium` verifier.
   * `.env.example` marks `SENSABLE_AUTH_JWT_HEADER` as required with `jwt-header`, with
     `Cf-Access-Jwt-Assertion` as its example.
   * The CHANGELOG has a Fixed entry, and a Changed entry with the upgrade steps below.

## Upgrading

An install already on `jwt-header`:

1. Set `SENSABLE_AUTH_JWT_HEADER` in `.env` to the header the proxy sends.
2. Run `./sensable setup`, then `./sensable up`. Pomerium is recreated when setup generated its
   secrets, and otherwise reloads the new config in place.
3. Point the proxy at Pomerium: its published port, or `sensable-pomerium` on the proxy network
   under `SENSABLE_TLS=proxy`. Pomerium keeps the ports it was already published on; only what it
   serves changes.

## Threat model

* **What crosses the boundary:** any HTTP request that reaches Pomerium's published port, from
  the operator's proxy or from anyone who can reach that port without it. Pomerium no longer
  checks identity under `jwt-header`; the request and its headers, the token header among them,
  are the client's.
* **Who controls it:** the operator's proxy for requests it sends; anyone else for requests that
  skip it.
* **What must be refused:**
  1. An API request without a valid token in the operator's header, including a valid token sent
     in `X-Pomerium-Jwt-Assertion` instead: the app refuses it (criterion 6).
  2. `/metrics` through Pomerium, in any of the path forms above: refused by Pomerium (criterion 4).
  3. A transport's frontend through Pomerium: no route for its host (criteria 2 and 4).
  4. A setup whose token header Pomerium would remove, which would leave every request without a
     token: refused at setup (criterion 5).
* **Public by design, as under lan-only:** the web app's files, `/healthz`, `/readyz`, the
  manifest, icons and favicon, `/api/v1/openapi.json` and `/api/v1/docs` where enabled, and
  Pomerium's own endpoints (`/.well-known/pomerium/jwks.json`, `/.pomerium/`).
* The repository's local suite runs `pip-audit`, `npm audit` and gitleaks (AGENTS.md,
  Dependencies), so dependency and secret scanning are in place.

## Acceptance criteria

1. Setup under `jwt-header` on a fresh root writes `data/pomerium/config.yaml`; run after a
   `pomerium` setup on the same root, it replaces that config with one holding no
   `authenticate_service_url`, `idp_provider`, user policy or `pass_identity_headers`
   (`app/tests/test_setup.py`).
2. `config_text` for `jwt-header` renders the routes of Behavior 2 in that order, for each TLS
   mode's listener, and no transport route (`app/tests/test_pomerium_render.py`). The property is
   the config's text, so the test reads it; criterion 4 serves it.
3. `pomerium_base` under `jwt-header` returns the verifier, domain, TLS mode and ACME email, and no
   users or IdP settings; under `acme`, `config_text` renders from it.
4. On the Pomerium image `compose.yaml` pins, serving the config setup renders under `jwt-header`
   and `SENSABLE_TLS=local`, with the secret files setup writes
   (`tests/ci/test_jwt_header_pomerium.py`, real Docker):
   * `/` reaches the stand-in ingress with `Cf-Access-Jwt-Assertion` unchanged;
   * a request carrying `X-Pomerium-Jwt-Assertion` reaches the stand-in without it;
   * `/metrics`, `/metrics/`, `/metrics;x`, `//metrics`, `/%6Detrics`, `/./metrics` and
     `/x/../metrics`, each sent as written, answer 403 and the stand-in sees none of them;
   * a host with no route answers 404.
5. Setup under `jwt-header` exits 2 with Behavior 4's message when `SENSABLE_AUTH_JWT_HEADER` is
   unset, empty, `X-Pomerium-Jwt-Assertion` or `x-pomerium-jwt-assertion`, and accepts
   `Cf-Access-Jwt-Assertion`.
6. The verifier `build_verifier` returns for `jwt-header` settings with `Cf-Access-Jwt-Assertion`
   accepts a valid token in that header and refuses, with 401, no token, a forged one, and a valid
   one sent only in `X-Pomerium-Jwt-Assertion` (`app/tests/test_auth.py`). The existing
   `test_rejections` and `test_hs256_alg_confusion_rejected` cover the other rejections of
   `JwtHeaderVerifier`, unchanged.
7. Setup under `jwt-header` generates the shared and cookie secrets on a fresh root and keeps
   values an earlier run generated; the IdP client secret file is empty.
8. The docs of Behavior 6 say what it lists: `docs/exposure.md` has the `jwt-header` section and
   the qualified Option A line, `.env.example` marks the header required with its example, and the
   CHANGELOG has the Fixed entry and the Changed entry with the upgrade steps. A read, not a test:
   the property is the text.

## Existing tests that change

In `app/tests/test_setup.py`: `JWT_ENV` gains `SENSABLE_AUTH_JWT_HEADER=Cf-Access-Jwt-Assertion`;
`test_another_verifiers_base_names_only_the_verifier` gives way to
`test_jwt_header_pomerium_passes_every_route_but_metrics`, which pins the base of criterion 3;
`test_jwt_header_writes_empty_files_that_pomerium_later_fills` and
`test_lan_only_generates_the_shared_and_cookie_secrets` become one test for both verifiers,
`test_other_verifiers_generate_the_shared_and_cookie_secrets` (criterion 7);
`test_jwt_header_keeps_the_secrets_already_generated` still holds. In
`app/tests/test_pomerium_render.py`, `test_another_verifier_exits` still holds, with the
`jwt-header` base as setup now writes it.

## Out of scope

* An identity check in the app on `/metrics`, the API's description or the web app's files, under
  any verifier.
* Running without Pomerium, or publishing the ingress for the operator's proxy directly.
* Checks on a hand-edited `data/app.env`; Behavior 4 is setup's, as env-passthrough.md's rule 3
  checks are.
* Transport frontends under `jwt-header`.

## Deferred

None.

## Assumptions

* `/metrics` is refused rather than routed to the ingress: no documented scraper reaches it
  through Pomerium under any verifier.
* The API's description and docs stay public under `jwt-header`: they describe the open-source
  API and carry no site data.
* The secrets are generated under `jwt-header` because Pomerium now runs there with a real config,
  as under lan-only.
* No new ADR: this applies [ADR-0033](../adr/0033-lan-only-behind-a-sign-in-free-pomerium.md)'s
  decision, a Pomerium config with public routes in front of the app, to `jwt-header`, and this
  spec records the differences.
* `/METRICS` reaches the app, whose routes match case-sensitively, so it serves no metrics there.
