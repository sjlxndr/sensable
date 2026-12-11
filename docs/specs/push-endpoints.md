<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: push subscriptions reach only the browser push services

Status: implemented (PR #275)

Issue: [#252](https://github.com/sjlxndr/sensable/issues/252).

## Requirement

The owner decided (2026-12-10): a push subscription's endpoint must belong to one of the browser
push services, checked against an allowlist of host names at registration and again at send time,
and each user's subscriptions are capped.

## Current behavior

- `add_sub` (`POST /api/v1/me/push-subscriptions`, `app/src/sensable/api/routes.py`) refuses an
  endpoint only when its scheme is not `https` (`PushSubscriptionIn.endpoint` is an `HttpUrl`).
  Any signed-in viewer can register any `https` URL.
- `Notifier.send` (`app/src/sensable/push.py`) POSTs to the stored endpoint through
  `pywebpush.webpush`, which uses `requests` and follows redirects.
- `test_sub` (`POST /api/v1/me/push-subscriptions/{id}/test`) answers 202 or 502, so a viewer
  learns whether a host the app can reach answers. The app sits on the `edge` network, which has
  egress, and on Docker networks shared with the stack's other services.
- `add_push_subscription` (`app/src/sensable/storage/repo.py`) replaces any row with the same
  endpoint and adds one; nothing limits how many a user holds.

## Design

1. `push.py` holds the allowlist as two sets, `PUSH_HOSTS` (exact host names) and
   `PUSH_DOMAINS` (domains whose subdomains are allowed), and a check,
   `push_service(endpoint) -> bool`. It parses the endpoint with `urllib.parse.urlsplit` and is
   true only when the scheme is `https`, the network location holds no `@` (no user name or
   password, not even an empty one), the port is absent or 443, and the host name, lowercased,
   either is in `PUSH_HOSTS` or ends in `.<domain>` for a domain in `PUSH_DOMAINS` with what comes
   before it one or more labels, none of them empty, and no trailing dot:
   - `PUSH_HOSTS`: `fcm.googleapis.com` (Chrome and Chromium-based browsers),
     `updates.push.services.mozilla.com` (Firefox);
   - `PUSH_DOMAINS`: `push.apple.com` (Safari; Apple documents its endpoints as any subdomain
     of it), `notify.windows.com` (Microsoft WNS, which Edge uses, on regional hosts).
   A domain matches only as whole labels: `web.push.apple.com`, `x.notify.windows.com` and
   `a.b.push.apple.com` pass; `xnotify.windows.com`, `.notify.windows.com`,
   `a..notify.windows.com` and `notify.windows.com` itself do not.
2. `add_sub` keeps its order: 409 when push is not configured, then the endpoint check, which
   replaces today's https-only check and its message, so every refused endpoint the handler
   decides gets the one message below. It checks `str(body.endpoint)`, the normalized string it
   stores and the send uses, never the raw request field (URL parsers disagree on some raw
   strings, such as a backslash before `@`), and refuses one `push_service` rejects with 422,
   "push endpoint is not a known browser push service", before anything is stored.
3. `Notifier.send` checks the stored endpoint first. One that `push_service` rejects is not sent
   to: the subscription is deleted, as a 404 or 410 from the service deletes one today, the send
   counts as `error` in `PUSH_SENT`, a warning is logged, and `send` returns False (so `test_sub`
   answers 502 as for any failed send). This removes subscriptions stored before this change.
4. `Notifier.send` passes `pywebpush` a fresh `requests` session for each send, from
   `push_session()`, with redirects turned off (`max_redirects = 0`), created and closed (in a
   `finally`, so on a failure too) inside the same `asyncio.to_thread` call as the send. A
   push service's answer cannot send the request elsewhere: `requests` raises `TooManyRedirects`,
   the send fails as an error, and the subscription is kept.
5. A user holds at most 10 subscriptions. `add_push_subscription`, in the transaction that adds
   one, keeps the new row and the user's 9 newest others (by `created_at`, then `id`) and deletes
   the rest, so a new browser always subscribes. Two adds racing for one user can leave 11 until
   that user's next add trims them; the cap bounds growth, not an instant.

## Threat model

- **What crosses the boundary:** the endpoint URL in a push subscription, sent by any signed-in
  user (viewer and up), and the push service's HTTP answer to the app's POST.
- **Who controls it:** the user who registers the subscription; the push service.
- **What must be refused**, each an acceptance criterion with its own test:
  - An endpoint on any host outside the allowlist: a private or loopback IP literal, `localhost`,
    a Docker service name, an unknown public host, a look-alike (`fcm.googleapis.com.evil.test`,
    `evilfcm.googleapis.com`, `xnotify.windows.com`, `push.apple.com.evil.test`), a bare listed
    domain (`push.apple.com`, `notify.windows.com`), a trailing dot (`fcm.googleapis.com.`), an
    empty label (`.notify.windows.com`, `a..notify.windows.com`), user information
    (`evil@fcm.googleapis.com`, `:pw@fcm.googleapis.com`), a non-`https` scheme, a port other
    than 443. (criterion 1)
  - A stored endpoint outside the allowlist at send time. (criterion 2)
  - A redirect from the push service. (criterion 3)
  - More than 10 subscriptions per user, once an add completes with no other add for that user
    in flight. (criterion 4)
- **Accepted residual risk:** the listed push services themselves receive what the app sends
  them, as they do today.
- The local suite (`.github/local-suite`) runs dependency and secret scanning (`pip-audit`,
  `npm audit`, gitleaks). No finding.

## In scope (acceptance criteria)

1. `POST /api/v1/me/push-subscriptions` answers 422 and stores nothing for each refused endpoint
   above, and 201 for an endpoint on each of the four services (`web.push.apple.com`,
   `a.b.push.apple.com` and a regional WNS host for the two domains). With push not configured
   it still answers 409 first.
2. `Notifier.send` with a stored endpoint outside the allowlist makes no request, deletes the
   subscription and returns False.
3. `Notifier.send` against a service that answers with a redirect does not follow it, returns
   False, and keeps the subscription. The test runs a local HTTP server that answers 307 and
   counts requests, and allows its address by patching `push_service` for that test only, so the
   real `pywebpush` call and the real `push_session()` are exercised; the redirect target is
   never requested.
4. An 11th subscription for a user leaves 10, the oldest gone and the new one kept, even when
   every row shares one `created_at`; another user's are untouched.
5. `CHANGELOG.md`, `docs/release-readiness.md` and the Delivery bullet in
   `docs/architecture.md` (which names the 404 and 410 deletions) record the change.

## Out of scope

- Making the allowlist configurable, or adding push services beyond the four, including
  Chrome's legacy `android.googleapis.com` endpoints, which Chrome stopped issuing in version 74
  (2019); a stored one is deleted at its next send like any other outside the list.
- Push services' own delivery, and the browser side of subscribing.

## Deferred

None.

## Assumptions

- The four services are where today's browsers' push subscriptions point: Chrome and other
  Chromium browsers on FCM, Firefox on Mozilla's autopush, Safari on Apple's web push service
  (documented by Apple as `*.push.apple.com`), Edge on WNS (`*.notify.windows.com`). Samsung
  Internet is assumed to use FCM, as other Chromium browsers do; no source confirmed it.
- The cap is 10 per user, with the oldest evicted rather than the new one refused, so subscribing
  from a new browser never fails.
- The tests live in `app/tests/test_push_endpoints.py`, which joins the TimescaleDB list in
  `.github/local-suite` and `AGENTS.md`, since criterion 4 is a storage query.
- A redirect from a push service is treated as a failed send rather than a gone subscription, since
  it says nothing about the subscription.
