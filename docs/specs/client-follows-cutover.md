<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: an open page moves to the new build after a cutover

Status: draft

Amends [blue-green-standup.md](blue-green-standup.md): its Deferred asset and API skew during a
switch is settled here.

## Audience

The operator switching colors with `./sensable cutover`, and whoever next changes the web app's
service worker (`web/src/sw.ts`, `web/src/lib/sw-update.ts`) or its event stream
(`web/src/lib/state.svelte.ts`). They use it to know when a page left open picks up a new build,
and what it runs until then.

## Requirement

Issue #232 asked whether a browser holding the old build breaks after a switch. Reading the web app
and the service worker:

* **Assets do not skew.** Every web module is imported eagerly (the registries'
  `import.meta.glob(..., { eager: true })`, and no dynamic `import()`), so a loaded page already
  holds all of its code. Its other assets are in its service worker's precache
  (`injectManifest.globPatterns` in `web/vite.config.ts`), which serves them while that worker
  controls the page, whether or not the new image still has them.
* **The API does skew.** Once a page has a registration, the browser looks for a new `sw.js` on a
  navigation, such as the page load itself, and otherwise only on a request or a push that arrives
  more than 24 hours after its last check (the Service Workers spec's soft update). The `register()` that
  `web/src/main.ts` calls at load fetches nothing for a registration that already exists. The app
  navigates on the client, so a page left open, such as a wall display, keeps running the old
  build against the new color's API until it is reloaded or that 24-hour check comes around.
* **The reload itself already exists.** Once a new worker is found it takes over at once
  (`skipWaiting` and `clients.claim` in `web/src/sw.ts`), and `reloadOnServiceWorkerUpdate` reloads
  a page that was already controlled when its controller changes.
* **Every cutover reopens the page's event stream.** The old color ends its held
  `/api/v1/events` streams as it stands down (blue-green-standup.md, criterion 7), and the page
  opens a new one to the new color, where its `onopen` resyncs. A page whose session has expired
  holds no stream; it reloads at sign-in.

What is missing is the step that connects the last two: nothing asks for the new `sw.js` when the
stream comes back.

## Behavior

1. **A reopened event stream checks for a new build.** Each time the page's event stream opens
   after its first open, the page asks its service worker registration for an update
   (`ServiceWorkerRegistration.update()`). The first open asks nothing, since the page load has
   just checked.
2. **A new build reloads the page once; the same build changes nothing.** When the server's `sw.js`
   differs from the one installed, the new worker installs and takes over, and the page reloads
   through `reloadOnServiceWorkerUpdate`, once. When it is the same, the browser installs nothing
   and the page does not reload. A cutover back to an older build is the same case: its `sw.js`
   differs too.
3. **A failed check is a warning.** When `update()` rejects, for example because the session expired
   and the proxy redirected `sw.js`, the page logs a console warning, as it does for a failed
   `register()`, and keeps running. The next reopen checks again.
4. **No service worker, no check.** Where the page registered none (the Vite dev server, or a
   browser without `navigator.serviceWorker`), a reopen does nothing more than it does today.

## In scope

* Behaviors 1 to 4, in `web/src/`.
* An amendment line in blue-green-standup.md.

### Acceptance criteria

1. A reopen of the event stream asks the registration for an update once; the first open does not.
2. An update that rejects logs a warning and throws nothing, and the next reopen asks again.
3. With no registration, and again with no `navigator.serviceWorker`, a reopen asks nothing and
   throws nothing.
4. On a running stack, a page open on one build, through `standup` of a second build and `cutover`
   to it, reloads with no user action and shows the second build's version stamp. A cutover
   between two colors running the same image leaves the page as it was, without a reload.

## Out of scope

* A grace window serving both colors' assets. The precache already serves an open page's assets.
* A version check through the API, such as a build ref on `/api/v1/me`. The service worker already
  tells one build from another.
* Warning before the reload. Input not yet saved is lost, as it already is when a new worker takes
  over on its own.
* The seconds between the ingress switch and the reload, during which the old page's resync talks to
  the new API. Its requests fail or succeed as they do today, and the reload follows.

## Deferred

None.

## Assumptions

* Criterion 4 is checked once against a running stack and recorded in the PR, not added to
  `make e2e`: an e2e test of it would build a second app image on every run, and the existing
  cutover test's probe page would lose its state to the reload.
* The check runs on every reopen, not only after a cutover. The page cannot tell a cutover from a
  network drop, and `update()` costs one `sw.js` request.
