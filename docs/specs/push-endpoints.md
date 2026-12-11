<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: push subscriptions reach only the browser push services

Status: draft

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

1. `push.py` holds the allowlist, `PUSH_SERVICES`, and a check, `push_service(endpoint) -> bool`,
   that is true only when the URL's scheme is `https`, its port is absent or 443, and its host
   name, lowercased, is one of:
   - `fcm.googleapis.com` (Chrome, Chromium-based browsers, Android);
   - `updates.push.services.mozilla.com` (Firefox);
   - `web.push.apple.com` (Safari on macOS and iOS);
   - a name ending in `.notify.windows.com` (Microsoft WNS, which Edge uses).
   The first three are exact names; only WNS, whose endpoints name a regional host, is matched by
   suffix, and then only as a whole label (`x.notify.windows.com`, never `xnotify.windows.com`).
2. `add_sub` refuses an endpoint `push_service` rejects with 422, "push endpoint is not a known
   browser push service", before anything is stored.
3. `Notifier.send` checks the stored endpoint first. One that `push_service` rejects is not sent
   to: the subscription is deleted, as a 404 or 410 from the service deletes one today, the send
   counts as `error` in `PUSH_SENT`, a warning is logged, and `send` returns False (so `test_sub`
   answers 502 as for any failed send). This removes subscriptions stored before this change.
4. `Notifier.send` passes `pywebpush` a `requests` session with redirects turned off
   (`max_redirects = 0`), so a push service's answer cannot send the request elsewhere. A
   redirect fails the send as an error; the subscription is kept.
5. A user holds at most 10 subscriptions. `add_push_subscription` deletes the user's oldest
   (by `created_at`) beyond the newest 10 after adding, in the same transaction, so a new browser
   always subscribes and the count never exceeds the cap.

## Threat model

- **What crosses the boundary:** the endpoint URL in a push subscription, sent by any signed-in
  user (viewer and up), and the push service's HTTP answer to the app's POST.
- **Who controls it:** the user who registers the subscription; the push service.
- **What must be refused**, each an acceptance criterion with its own test:
  - An endpoint on any host outside the allowlist: a private or loopback IP literal, `localhost`,
    a Docker service name, an unknown public host, a look-alike (`fcm.googleapis.com.evil.test`,
    `evilfcm.googleapis.com`, `xnotify.windows.com`), a non-`https` scheme, a port other than
    443. (criterion 1)
  - A stored endpoint outside the allowlist at send time. (criterion 2)
  - A redirect from the push service. (criterion 3)
  - More than 10 subscriptions per user. (criterion 4)
- **Accepted residual risk:** the listed push services themselves receive what the app sends
  them, as they do today.
- The local suite (`.github/local-suite`) runs dependency and secret scanning (`pip-audit`,
  `npm audit`, gitleaks). No finding.

## In scope (acceptance criteria)

1. `POST /api/v1/me/push-subscriptions` answers 422 and stores nothing for each refused endpoint
   above, and 201 for one endpoint on each of the four services.
2. `Notifier.send` with a stored endpoint outside the allowlist makes no request, deletes the
   subscription and returns False.
3. `Notifier.send` against a service that answers with a redirect does not follow it, returns
   False, and keeps the subscription.
4. An 11th subscription for a user leaves 10, the oldest gone; another user's are untouched.
5. `CHANGELOG.md` and `docs/release-readiness.md` record the change.

## Out of scope

- Making the allowlist configurable, or adding push services beyond the four.
- Push services' own delivery, and the browser side of subscribing.

## Deferred

None.

## Assumptions

- The four host names are where today's browsers' push subscriptions point: Chrome and other
  Chromium browsers on FCM, Firefox on Mozilla's autopush, Safari on Apple's web push service,
  Edge on WNS.
- The cap is 10 per user, with the oldest evicted rather than the new one refused, so subscribing
  from a new browser never fails.
- A redirect from a push service is treated as a failed send rather than a gone subscription, since
  it says nothing about the subscription.
