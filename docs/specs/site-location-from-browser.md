<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the site's location from the browser

Status: implemented (PR #346)

Amends [scheduled-events.md](scheduled-events.md): the suggestion it deferred (#318) is offered
here. Changes the `Permissions-Policy` header that `app/src/sensable/api/security.py` sends
(docs/architecture.md, Headers).

## Audience

An admin setting up sunrise and sunset events, and whoever next changes `SiteSettings.svelte` or
the app's security headers. They use it to know what the button fills in, when it is offered, and
why the page may now ask for location.

## Requirement

Sunrise and sunset events need the site's latitude and longitude (scheduled-events.md, Behavior 1),
and today an admin types them. The admin setting them up is usually at the site, so the browser
can supply them (issue #318).

The app sends `Permissions-Policy: camera=(), microphone=(), geolocation=(), payment=(), usb=()`
(`BASE_HEADERS`), which disables the browser's location API on every page it serves, so the page
cannot ask for it today.

## Behavior

1. **A button fills the fields from the browser's location.** In Site settings, in the "Name,
   time zone and location" group while the area is managed in Sensable (`site_source` is
   `database`), a plain (not `primary`) button "Use this device's location" sits after the
   Longitude field and before the note that sunrise and sunset events need them. A press first
   clears the group's alert and the section's status, then calls
   `navigator.geolocation.getCurrentPosition` once with `{ enableHighAccuracy: false, timeout:
   15000, maximumAge: 600000 }`. On a position it sets Latitude and Longitude to the coordinates
   rounded with `Number(x.toFixed(2))` (an exact half away from zero, the same for negatives; a
   value that rounds to zero shows and is sent as 0), marks the group edited as typing does, and
   sets the section's status to `Filled in from this device's location. Save to keep it.` Nothing
   is saved until the admin presses the group's save button.
2. **A pending request says so and ignores further presses.** While it is pending, the status
   reads `Asking this browser for its location...`, and the button carries `aria-disabled="true"`
   and ignores presses, keeping its focus.
3. **A refusal or failure says so in the group.** When the browser answers with an error, the
   status clears and the group's alert reads, by its code: `PERMISSION_DENIED`: `Location not
   shared: the browser was not allowed to give it.`; `POSITION_UNAVAILABLE`: `Location
   unavailable on this device.`; `TIMEOUT`: `Location took too long; try again or type it.` The
   fields keep what they held, and the button takes presses again.
4. **The page may ask for location.** `BASE_HEADERS` sends `geolocation=(self)` in place of
   `geolocation=()`, and the rest of the header as it is. The browser still asks the user before
   it gives a position.

## In scope

* Behaviors 1 to 3 in `web/src/components/SiteSettings.svelte`, tested in
  `web/src/components/SiteSettings.test.ts`.
* Behavior 4 in `BASE_HEADERS`, with a test of the header the app sends in `app/tests/test_api.py`.
* Criterion 7 as a test in `tests/e2e/test_e2e.py`, after the one that sets a sunset event, with
  a made-up position.
* The Deferred bullet for #318 in scheduled-events.md, replaced by an amendment line pointing here.
* A CHANGELOG entry.

### Acceptance criteria

1. With the area in Sensable and a browser position of 12.34567, -45.67891, pressing the button
   calls `getCurrentPosition` with the options of Behavior 1, sets Latitude to 12.35 and Longitude
   to -45.68, shows the filled-in status, and sends no request; saving then sends those numbers.
2. A position of -45.6751, 45.6751 fills -45.68 and 45.68; -0.125, 0.125 (exact halves) fills
   -0.13 and 0.13; -0.001, 0.004 fills 0 and 0, and saving sends `0` for both.
3. While the request is pending, the status shows the asking line, the button has
   `aria-disabled="true"`, and a second press makes no second call.
4. With the browser answering each error code, the group's alert shows that code's message, the
   status is empty, and the fields keep their values. A press after a failure clears the alert,
   and a press after a success clears the filled-in status.
5. With the area in the file, the button is absent.
6. A response from the app carries `Permissions-Policy: camera=(), microphone=(),
   geolocation=(self), payment=(), usb=()`.
7. On a running stack behind Pomerium, in Chromium with location permission granted and a set
   position, pressing the button fills the fields and saving stores them; the page's response
   carries `geolocation=(self)` after Pomerium.

## Threat model

What crosses the boundary: a position from the admin's own browser, which the admin's device
controls, into two form fields the admin could type anything into already. It reaches the server
only through the existing `PATCH /site/settings`, whose refusals scheduled-events.md's Threat model
item 6 lists and this leaves unchanged; item 7 keeps the coordinates from anyone but an admin, also
unchanged. The header change lets the app's own pages ask the browser for a position; `(self)`
keeps it from any other origin, the CSP admits only the app's own scripts (except the
development-only Swagger page, `DOCS_CSP`, which gets the same header), and the browser asks the
user first. Refused, each with its test: a non-admin never sees the button, since the
Administration page renders no section for one (`Admin.test.ts`, "tells anyone else it is for
admins, and shows no section") and `GET /site/settings` is admin-only; a position is never sent to
the server without the save button (criterion 1).

The repository's CI (`.github/local-suite`) already runs dependency scanning (`pip-audit`, `npm
audit`) and secret scanning (gitleaks).

## Out of scope

* Filling in the time zone from the browser. The zone list already offers the browser's zones, and
  a site's zone is chosen, not measured.
* Asking for location anywhere else, or keeping it in the browser.
* Precision beyond 2 decimal places from the button; an admin may type more.

## Deferred

None.

## Assumptions

* The admin pressing the button is at the site, and reviews the values before saving. A browser
  without GPS gives a Wi-Fi or IP position that can be kilometers off (more behind a VPN); the
  admin sees the numbers and can type others.
* Two decimal places (about 1 km) move sunrise and sunset by a few seconds, and store a less exact
  position of the admin's home than the browser gives.
* Every documented mode serves the page over HTTPS (lan-only requires `SENSABLE_TLS=local`; the
  tunnel and proxy modes terminate TLS in front of Pomerium), and every browser the app supports
  has `navigator.geolocation`, so the button is not hidden for either; a browser that still
  refuses answers `PERMISSION_DENIED`, which Behavior 3 shows.
* `PERMISSION_DENIED` also covers a Permissions-Policy block, so a proxy that sets its own header
  shows the same message as a user's refusal. Pomerium and the ingress add none; an operator's own
  reverse proxy in front of the tunnel or proxy mode is not checked.
* Under `SENSABLE_TLS=local` with the local CA not trusted, a browser may refuse location even
  after the warning is accepted; that is the same `PERMISSION_DENIED` message.
* The installed app (standalone) asks for location as a tab does; iOS may ask again each launch.
* A 10-minute-old cached position and no high accuracy answer quickly; the site does not move.
* The status line keeps the section's existing pattern, a `role="status"` element rendered with
  its text, which some screen readers do not announce; that is the section's, filed as
  [#347](https://github.com/sjlxndr/sensable/issues/347).
* jsdom defines no `navigator.geolocation`, so the tests define it; the existing tests never
  press the button.
* Criterion 7 was also checked once on 2026-12-19 in Playwright 1.65.2's Chromium 159, Firefox 159
  and WebKit 27.2, in a throwaway copy of the e2e stack (not committed): Chromium and WebKit in one
  run, Firefox in a second with certificate errors ignored, after it failed the first on the stack's
  CA (`SEC_ERROR_UNKNOWN_ISSUER`) with the CA installed through its `policies.json`. WebKit on Linux
  is not iOS Safari, and the installed iOS PWA is still untried. In all three the button filled the
  fields, saving stored them, and the response after Pomerium carried `geolocation=(self)`.
