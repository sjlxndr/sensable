# Spec: admin-set app icons

Status: draft

Amends [site-settings.md](site-settings.md), whose Deferred item T5's icons
([#166](https://github.com/sjlxndr/zbui/issues/166)) this settles.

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
   WebP image. The page draws it, whole and centered, into each size:
   * `icon_192` and `icon_512` on a transparent background, filling the square;
   * `maskable_512` on the site's theme color, scaled to 80% of the square, the safe zone
     Android crops to;
   * `apple_180` on the site's theme color, filling the square (iOS shows transparency as
     black).

   A non-square image keeps its proportions and leaves bands of background. The page shows the
   four results before they are saved, and says that icons are public.
3. **`PUT /api/v1/site/icons`**, admin only, takes `{"icon_192", "icon_512", "maskable_512",
   "apple_180"}`, each the PNG's bytes in standard base64, all four required. It stores the set,
   writes one audit row (`site_settings.icons`, target `icons`, detail each icon's SHA-256),
   publishes `site`, and answers the icons in force (Behavior 6). A set equal to the one in
   force writes and publishes nothing.
4. **`DELETE /api/v1/site/icons`**, admin only, removes the set, writes one audit row
   (`site_settings.icons`, target `icons`, detail `{"reset": true}`), publishes `site`, and
   answers the icons in force. With no set stored it writes and publishes nothing.
5. **Served.** A stored icon is served at `/icons/site/<name>-<first 16 hex digits of its
   SHA-256>.png` with no session, as `image/png`, with `Cache-Control: public,
   max-age=31536000, immutable`. Any other path under `/icons/site/` answers 404. The
   built-in files stay where they are and are served as before.
6. **Where they appear.**
   * `/manifest.webmanifest` lists the stored set's `icon_192`, `icon_512` and
     `maskable_512` URLs (purpose `maskable` on the last) in place of the built-in ones.
   * `GET /api/v1/site` gains `apple_touch_icon`, the URL in force; the page sets
     `link[rel=apple-touch-icon]` to it whenever it applies the branding.
   * `GET /api/v1/site/settings` gains `icons`: `source` (`built-in` or `uploaded`) and the
     four URLs in force by name.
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
4. A decoded icon over 512 KiB: 422, nothing written.
5. A decoded icon that does not start with the PNG signature followed by an `IHDR` chunk, or
   whose `IHDR` width or height is not its name's size: 422 naming the icon, nothing written.
6. An icon read as anything but an image: every `/icons/site/` response carries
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
   cache header and `nosniff`; a wrong hash, an unknown name, or any icon after `DELETE`
   answers 404. API tests.
4. The manifest, `GET /site` and `GET /site/settings` name the URLs in force before, after
   `PUT` and after `DELETE`, with no restart; a set stored before services are built is served
   after they are. API tests.
5. The migration adds the table and its downgrade drops it. Migration test, on SQLite and
   TimescaleDB.
6. The UI: the section is shown to admins only; picking an image shows four previews of the
   right sizes; Save sends the four, Use the built-in icon sends `DELETE`, and each shows a
   refusal and announces success; `link[rel=apple-touch-icon]` follows `GET /site`. Component
   tests, with the drawing stubbed.
7. The drawing: for a non-square image, each output is a square PNG of its size, the image
   centered with its proportions kept, `maskable_512` inset to 80% on the theme color.
   Checked in Chromium by the e2e run (8).
8. e2e: an admin picks an image and saves; the manifest then names `/icons/site/` URLs, each of
   which answers, without a session, a PNG of its size; Use the built-in icon puts the
   built-in URLs back.
9. Docs and checks: CHANGELOG, site-settings.md's Deferred item pointing here,
   `docs/architecture.md`'s manifest row, `docs/api/openapi.json`, and this spec's Status line.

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
* 80% for the maskable icon's inset, the common choice for the circle Android crops to.
* The theme color as the background for the maskable and Apple icons, so they match the
  installed app's bar.
* 512 KiB per icon: a flat logo at 512 pixels is a few tens of KiB; a photograph can exceed it,
  and the refusal says so.
* JSON with base64 rather than a multipart upload: the app has no multipart parser, and the
  four go in one request, so the set changes whole. The body stays well under the ingress's
  25 MB limit.
* Pomerium's existing public `/icons/` prefix covers `/icons/site/`, so no route changes.
* A hashed URL per stored icon, so browsers and the service worker never serve an old icon
  under a new set's URL, and the built-in files the service worker precaches are never
  shadowed.
