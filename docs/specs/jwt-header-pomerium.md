<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: Pomerium fronts jwt-header with public routes, and the header must be the proxy's own

Status: proposed (issue #270)

Amends [lan-only-stack.md](lan-only-stack.md) (its Out of scope item on `jwt-header`),
[env-passthrough.md](env-passthrough.md) (its Deferred item on whether `jwt-header` starts
Pomerium), [https-port.md](https-port.md) (setup now renders Pomerium routes under `jwt-header`
too) and [secrets-as-files.md](secrets-as-files.md) (Behavior 3 and criterion 3: under
`jwt-header` the shared and cookie secrets are generated, as under the other verifiers).

## Requirements as stated by the owner

* Issue [#270](https://github.com/sjlxndr/sensable/issues/270), done when: "Setup under
  `jwt-header` leaves Pomerium in a defined state (not started, or a config the spec names), and a
  test shows a `pomerium` → `jwt-header` switch does not keep the earlier config serving."
* Asked whether Pomerium should stay in front of `jwt-header` with every route public, as it does
  for lan-only, or not run at all, the owner chose **public pass-through** (2026-12-15).

## Audience

Whoever implements or reviews #270, and the gate reviewer. An operator running another
identity-aware proxy (Cloudflare Access is the example `.env.example` gives) reads the result in
`.env.example` and the CHANGELOG.

Conflicts among the stated constraints, and how this spec settles each:

* **Public routes against a proxy that is supposed to be the only way in.** Pomerium publishes its
  ports in every TLS mode but `proxy`, so a client that skips the operator's proxy reaches
  Pomerium directly. The app checks the token on every API route, but not on `/metrics`, the
  web app's files, the health routes or the API's description (readme-presentation.md, claim 6).
  Settled: Pomerium refuses `/metrics` under `jwt-header`; the rest carries no site data and stays
  public, as it is under lan-only.
* **The app's default header against Pomerium in front.** `auth_jwt_header` defaults to
  `X-Pomerium-Jwt-Assertion`, and the pinned Pomerium image removes that header from every request
  it passes on, in any letter case (checked on `pomerium/pomerium:nonroot-v0.34.2`, 2026-12-15).
  Other headers, other `X-Pomerium-*` names among them, pass through. Settled: setup refuses
  `jwt-header` unless `SENSABLE_AUTH_JWT_HEADER` names another header.
* **lan-only's renderer against transport routes.** Under lan-only every transport route is
  public. A transport's frontend cannot check the operator's token, so under `jwt-header` it would
  be open to anyone reaching Pomerium. Settled: no transport route under `jwt-header`.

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
   verifier. Under `jwt-header`, `pomerium_base` returns the verifier, the domain and the TLS mode,
   and `render_pomerium` reads no users list. The config replaces whatever an earlier verifier
   left, so a switch from `pomerium` leaves no `authenticate_service_url`, `idp_provider` or
   policy behind.
2. **The config.** `pomerium.config_text` for `jwt-header` renders, in this order:
   * `/metrics` on the app's domain, refused for everyone (a policy that rejects every request);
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
6. **Docs.** `.env.example` marks `SENSABLE_AUTH_JWT_HEADER` as required with `jwt-header`, with
   `Cf-Access-Jwt-Assertion` as its example, and says Pomerium stays in front with public routes
   and refuses `/metrics`. The CHANGELOG says the same under Fixed.

## Threat model

* **What crosses the boundary:** any HTTP request that reaches Pomerium's published port, from
  the operator's proxy or from anyone who can reach that port without it. Pomerium no longer
  checks identity under `jwt-header`; the request and its headers, the token header among them,
  are the client's.
* **Who controls it:** the operator's proxy for requests it sends; anyone else for requests that
  skip it.
* **What must be refused:**
  1. An API request without a valid token in the operator's header: the app refuses it, as the
     `jwt-header` verifier does today (criterion 6).
  2. `/metrics` through Pomerium: refused by Pomerium under `jwt-header` (criterion 4).
  3. A transport's frontend through Pomerium: no route for its host, so Pomerium passes nothing
     to it (criterion 2).
  4. A setup whose token header Pomerium would remove, which would leave every request without a
     token: refused at setup (criterion 5).
* The repository's local suite runs `pip-audit`, `npm audit` and gitleaks (AGENTS.md,
  Dependencies), so dependency and secret scanning are in place.

## Acceptance criteria

1. Setup under `jwt-header` on a fresh root writes `data/pomerium/config.yaml`; run after a
   `pomerium` setup on the same root, it replaces that config with one holding no
   `authenticate_service_url`, `idp_provider`, `policy` naming a user, or `pass_identity_headers`
   (`app/tests/test_setup.py`).
2. `config_text` for `jwt-header` renders the routes of Behavior 2 in that order, for each TLS
   mode's listener, and no transport route even when the base names one
   (`app/tests/test_pomerium_render.py`).
3. `pomerium_base` under `jwt-header` returns the verifier, domain and TLS mode, and no users or
   IdP settings.
4. On the Pomerium image `compose.yaml` pins, serving the config setup renders under `jwt-header`
   with the secret files setup writes, a request to `/` reaches the stand-in ingress with the
   operator's header (`Cf-Access-Jwt-Assertion`) unchanged, and `/metrics` is refused without
   reaching it (`tests/ci/test_jwt_header_pomerium.py`, real Docker).
5. Setup under `jwt-header` exits 2 with Behavior 4's message when `SENSABLE_AUTH_JWT_HEADER` is
   unset, empty, `X-Pomerium-Jwt-Assertion` or `x-pomerium-jwt-assertion`, and accepts
   `Cf-Access-Jwt-Assertion`.
6. The app under `jwt-header` refuses an API request with no token or a forged one:
   `test_rejections` and `test_hs256_alg_confusion_rejected` in `app/tests/test_auth.py`, which run
   `JwtHeaderVerifier`, the class `build_verifier` returns for `jwt-header`. Unchanged.
7. Setup under `jwt-header` generates the shared and cookie secrets on a fresh root and keeps
   values an earlier run generated; the IdP client secret file is empty.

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
  through Pomerium under any verifier, so nothing that works today stops working.
* The API's description and docs stay public under `jwt-header`: they describe the open-source
  API and carry no site data.
* The secrets are generated under `jwt-header` because Pomerium now runs there with a real config,
  as under lan-only.
