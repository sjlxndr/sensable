# Spec: admin-set app icons

Status: implemented (PR #352)

Amends [site-settings.md](site-settings.md): it settles that spec's Deferred item, T5's icons
([#166](https://github.com/sjlxndr/sensable/issues/166)), and supersedes what its Behavior 6
says about the icons the manifest lists.

**Audience:** whoever implements or reviews #166, and later whoever adds another image to the
Site settings section. It says what an admin can upload, how the sizes are made, where the
images are served, and what the API refuses.

**Where the constraints conflict:**

* Browsers fetch icons without credentials, so an uploaded icon is public; the rest of an
  admin's settings are not. The icons are as public as the built-in ones are today, and the UI
  says so.
* One image picked (the owner's choice, 2026-12-18) against four sizes needed: the browser
  makes the sizes, so the server needs no image library and decodes nothing; it checks each
  PNG's header only, and so cannot tell a well-formed image from one that only starts like one.
  Browsers decode the icons, as they decode every other image, so the server's check guards
  only what it can promise: the type and the size.

## Problem

The installed app's icons are the files in `web/public/icons`: `icon-192.png`, `icon-512.png`
and `icon-maskable-512.png`, which `MANIFEST` in `app/src/sensable/api/app.py` lists, and
`apple-touch-icon.png` (180 pixels), which `web/index.html` names. Only a code change alters
them.

## Behavior

1. **The icon set.** An admin replaces the four icons as one set, or puts the built-in set
   back. Each icon has a name and a size: `icon_192` (192), `icon_512` (512),
   `maskable_512` (512) and `apple_180` (180), each a square PNG of that many pixels.
2. **Made in the browser.** Under **Admin → Site → App icon**, the admin picks one PNG, JPEG or
   WebP image. The page decodes it with `createImageBitmap` and draws it, whole and centered,
   into each size on a canvas, then encodes each as PNG:
   * `icon_192` and `icon_512` on a transparent background, filling the square;
   * `maskable_512` on the site's theme color, inside a centered square box of 0.8/√2 (about
     57%) of the side, so the whole image lies inside the circle of 80% diameter that Android
     may crop to and no part of it is cut;
   * `apple_180` on the site's theme color, filling the square (iOS shows transparency as
     black).

   A non-square image keeps its proportions and leaves bands of background. The page shows the
   four results before they are saved, as `data:` URLs (the page's CSP, `img-src 'self' data:`,
   is unchanged and refuses `blob:`), each with alternative text naming its size, and says that
   icons are public. The file input has a visible label; success is announced in the group's
   status line, and a refusal is shown as an alert. A save that fails for any reason, including
   a 413 from a proxy in front of Sensable, shows as a failure to save.
3. **`PUT /api/v1/site/icons`**, admin only, takes `{"icon_192", "icon_512", "maskable_512",
   "apple_180"}`, each the PNG's bytes in standard base64, all four required; the request schema
   caps each string at 699,052 characters (512 KiB as base64), so a longer one is refused before
   it is decoded. It stores the set, writes one audit row (`site_settings.icons`, target
   `icons`, detail each icon's SHA-256), publishes `site`, and answers the `icons` object of
   Behavior 6. A set equal to the one in force writes and publishes nothing.
4. **`DELETE /api/v1/site/icons`**, admin only, removes the set, writes one audit row
   (`site_settings.icons`, target `icons`, detail `{"reset": true}`), publishes `site`, and
   answers the `icons` object of Behavior 6. With no set stored it writes and publishes nothing.
5. **Served.** A stored icon is served at `/icons/site/<name>-<first 16 hex digits of its
   SHA-256>.png` with no session, as `image/png`, with `Cache-Control: public, max-age=31536000,
   immutable`. Any other path under `/icons/site/`, the bare prefix (with or without its slash)
   and nested paths included, answers 404: the route takes the whole prefix and is registered
   before the page's catch-all, which would otherwise answer `index.html`. The built-in files
   stay where they are and are served as before.
6. **Where they appear.**
   * `/manifest.webmanifest` lists the stored set's `icon_192`, `icon_512` and
     `maskable_512` URLs (purpose `maskable` on the last) in place of the built-in ones.
   * `GET /api/v1/site` gains `apple_touch_icon`, the URL in force; the page sets
     `link[rel=apple-touch-icon]` to it whenever it applies the branding. Until `GET /site`
     answers, the page carries the built-in link from `web/index.html`.
   * `GET /api/v1/site/settings`, and so `PATCH /site/settings`, which answers like it, gains
     `icons`: `source` (`built-in` or `uploaded`) and `urls`, the four URLs in force by name.
7. **Storage.** A new table, `site_icons` (`name` primary key, `png` bytes), added by an
   expand-only migration. The set and its audit row are written in one transaction. The set is
   read when services are built and kept in memory.

## Threat model

**What crosses the boundary:** an admin's image bytes, through the browser, to the API; then
from the app to every browser that loads Sensable or its manifest, signed in or not.

**Accepted:**

* The icons are readable without a session, as the built-in ones and the manifest are today.
* An admin can show an offensive or misleading icon to every user; the change is audited with
  who made it, and any admin can put the built-in set back.
* The server does not decode the images. A file that starts as a valid PNG and holds anything
  after its header is stored and served as `image/png`; browsers decode it in their own image
  decoder or refuse it.

**Refused:**

1. A viewer or operator calling `PUT` or `DELETE /site/icons`: 403, nothing written.
2. Either failing the existing CSRF check: 403, nothing written.
3. A body missing one of the four, with an unknown key, or with a value that is not a string
   of standard base64: 422, nothing written.
4. An icon over 512 KiB, as a base64 string longer than the schema's cap or as decoded
   bytes: 422, nothing written.
5. A decoded icon that does not start with the PNG signature followed by an `IHDR` chunk, or
   whose `IHDR` width or height is not its name's size: 422 naming the icon, nothing written.
6. An icon read as anything but an image: every icon served from `/icons/site/` carries
   `Content-Type: image/png` and the existing `X-Content-Type-Options: nosniff`.

The local suite already runs dependency scanning (`pip-audit`, `npm audit`) and secret scanning
(gitleaks), so there is no scanning finding to file.

## In scope

Acceptance criteria:

1. `PUT` stores, audits once, publishes `site` once and answers the new URLs; a second `PUT` of
   the same set writes and publishes nothing; `DELETE` returns to the built-in URLs, audits
   once and publishes once, and a second `DELETE` does nothing. API tests.
2. Each refusal in the Threat model, with nothing written. API tests that fail with the check
   removed.
3. A stored icon is served with no session, with the bytes stored, `image/png`, the immutable
   cache header and `nosniff`; a wrong hash, an unknown name, `/icons/site/`, a nested path
   under it, or any icon after `DELETE` answers 404. API tests.
4. The manifest, `GET /site` and `GET /site/settings` name the URLs in force before, after
   `PUT` and after `DELETE`, with no restart; a set stored before services are built is served
   after they are. API tests.
5. The migration adds the table and its downgrade drops it. Migration test, on SQLite and
   TimescaleDB.
6. The UI: the section is shown to admins only; picking an image shows four previews with
   their sizes in their alternative text; Save sends the four, Use the built-in icon sends
   `DELETE`, and each announces success or shows the refusal, a non-API failure included;
   `link[rel=apple-touch-icon]` follows `GET /site`. Component tests, with the drawing stubbed.
7. The drawing, in Chromium in the e2e run: the admin picks a non-square image of one solid
   color other than the theme color (twice as wide as tall). Decoded in the page, each served
   icon is a square of its size; in `icon_512` the center pixel is the image's color and a pixel
   in the band above the image is transparent; in `maskable_512`, on the center line, a pixel
   just inside the 57% box's left edge is the image's color and one just outside it is the theme
   color; in `apple_180` a pixel in the band is the theme color.
8. e2e: after the admin saves, the manifest names `/icons/site/` URLs, each answering a PNG
   without a session; Use the built-in icon puts the built-in URLs back. With a screenshot of
   the section.
9. Docs and checks: CHANGELOG; README's Site section line; site-settings.md's Deferred item
   pointing here, the icons clause of its Behavior 6 manifest bullet and the icons line of its
   conflicts list marked superseded; docs/plans/configurability.md (C8 and the T5 row);
   `docs/architecture.md`'s manifest row; `docs/api/openapi.json`; the new core storage test
   file in the TimescaleDB lists of `.github/local-suite` and AGENTS.md; and this spec's Status
   line.

## Out of scope

* `favicon.ico`, the browser tab's icon, and `badge-72.png`, which nothing uses.
* Choosing each size's image separately, cropping, or a padding control.
* A file key in `config/sensable.yaml`: as with the description and theme color, there is none.
* Redrawing the icons when the theme color changes later; the admin picks the image again.

## Deferred

None.

## Assumptions

* Resize in the browser, the owner's choice (2026-12-18), over a server image library or one
  upload per size.
* The maskable icon's whole image inside the 80% circle (a 57% box) rather than an 80% box,
  which the circular mask would cut the corners of; a smaller logo is the cost.
* The theme color as the background for the maskable and Apple icons, so they match the
  installed app's bar.
* 512 KiB per icon: a flat logo at 512 pixels is a few tens of KiB; a photograph can exceed it,
  and the refusal says so.
* JSON with base64 rather than a multipart upload: the app has no multipart parser, and the
  four go in one request, so the set changes whole. The worst case, about 2.8 MB, is under the
  ingress's 25 MB limit; a host proxy in front (`SENSABLE_TLS=proxy`) may allow less (nginx's
  default is 1 MB), which a flat logo's set, a few hundred KB at most, stays under. A refusal
  there shows as a failure to save.
* iOS reads the `apple-touch-icon` link in the page as it stands at Add to Home Screen, which
  is after `GET /site` has answered; it keeps what it copied at install (site-settings.md).
  Not checked on an iOS device.
* Pomerium's existing public `/icons/` prefix covers `/icons/site/`, so no route changes.
* A hashed URL per stored icon, so browsers and the service worker never serve an old icon
  under a new set's URL, and the built-in files the service worker precaches are never
  shadowed.
