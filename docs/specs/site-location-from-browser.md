<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: the site's location from the browser

Status: draft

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
   `database`), a button "Use this device's location" sits after the Latitude and Longitude
   fields. It calls `navigator.geolocation.getCurrentPosition` once, without high accuracy, with
   a 15 s timeout and a cached position up to 10 minutes old accepted. On a position it sets
   Latitude and Longitude to the coordinates rounded to 2 decimal places, marks the group edited
   as typing does, and announces `Filled in from this device's location. Save to keep it.` in the
   section's status. Nothing is saved until the admin presses the group's save button.
2. **It is offered only where it can work.** The button is absent while the area is managed in
   `config/sensable.yaml`, and when the page is not a secure context (`window.isSecureContext`
   false) or the browser has no `navigator.geolocation`.
3. **A refusal or failure says so in the group.** While a request is pending, the button is
   disabled. When the browser answers with an error, the group's alert reads, by its code:
   `PERMISSION_DENIED`: `Location not shared: the browser was not allowed to give it.`;
   `POSITION_UNAVAILABLE`: `Location unavailable on this device.`; `TIMEOUT`:
   `Location took too long; try again or type it.` The fields keep what they held.
4. **The page may ask for location.** `BASE_HEADERS` sends `geolocation=(self)` in place of
   `geolocation=()`, and the rest of the header as it is. The browser still asks the user before
   it gives a position.

## In scope

* Behaviors 1 to 3 in `web/src/components/SiteSettings.svelte`, tested in
  `web/src/components/SiteSettings.test.ts`.
* Behavior 4 in `BASE_HEADERS`, with a test of the header the app sends.
* The Deferred bullet for #318 in scheduled-events.md, replaced by an amendment line pointing here.
* A CHANGELOG entry.

### Acceptance criteria

1. With the area in Sensable and a browser location of 12.34567, -45.67891, pressing the button
   sets Latitude to 12.35 and Longitude to -45.68, shows the status line, and sends no request;
   saving then sends those numbers.
2. With the area in the file, with `isSecureContext` false, and with no `navigator.geolocation`,
   the button is absent.
3. With the browser answering each error code, the group's alert shows that code's message and
   the fields keep their values.
4. A response from the app carries `Permissions-Policy: camera=(), microphone=(),
   geolocation=(self), payment=(), usb=()`.
5. On a running stack behind Pomerium, in Chromium with location permission granted and a set
   position, pressing the button fills the fields and saving stores them; the page's response
   carries `geolocation=(self)`.

## Threat model

What crosses the boundary: a position from the admin's own browser, which the admin's device
controls, into two form fields the admin could type anything into already. It reaches the server
only through the existing `PATCH /site/settings`, whose refusals scheduled-events.md's Threat model
lists (items 6 and 7) and this leaves unchanged. The header change lets the app's own pages ask the
browser for a position; `(self)` keeps it from any framed or other origin, the CSP admits only the
app's own scripts, and the browser asks the user first. Refused, each with its own test: a
non-admin never sees the button, since Site settings is admin-only (an existing test); a position
is never sent to the server without the save button (criterion 1).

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

* Two decimal places (about 1 km) move sunrise and sunset by a few seconds, and store a less exact
  position of the admin's home than the browser gives.
* The button's absence in an insecure context covers lan-only over plain HTTP, where browsers
  refuse location anyway.
* Accepting a 10-minute-old cached position and no high accuracy answers quickly on a laptop
  without GPS; the site does not move.
