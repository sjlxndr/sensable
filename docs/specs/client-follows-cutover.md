<!-- SPDX-License-Identifier: Apache-2.0 -->
# Spec: an open page moves to the new build after a cutover

Status: implemented (PR #344)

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
  navigation, such as the page load itself, and otherwise only on a request or a push that
  arrives more than 24 hours after its last check (the W3C Service Workers spec, Handle Fetch and
  Soft Update). The `register()` that `web/src/main.ts` calls at load fetches nothing for a
  registration that already exists (the same spec, Register). The app navigates on the client, so
  a page left open, such as a wall display, keeps running the old build against the new color's
  API until it is reloaded or that 24-hour check comes around.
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

1. **Every open of the event stream checks for a new build.** Each time the page's event stream
   opens, the first time included, the page gets its registration with
   `navigator.serviceWorker.getRegistration()` and asks it for an update
   (`ServiceWorkerRegistration.update()`). The first open asks too: the load's own check may not
   have run, as when the page loaded offline from the precached shell, and one more `sw.js`
   request costs nothing that matters.
2. **A new build reloads a controlled page once; the same build changes nothing.** When the
   server's `sw.js` differs from the one installed, the new worker installs and takes over. A page
   that a worker controlled when it loaded then reloads through `reloadOnServiceWorkerUpdate`,
   once. When `sw.js` is the same, the browser installs nothing and the page does not reload. A
   cutover back to an older build is the same case: its `sw.js` differs too.
3. **A failed check is a warning.** When `update()` rejects, for example on a 503 during the
   cutover's pause or a network drop, the page logs a console warning, as it does for a failed
   `register()`, and keeps running. The next open checks again.
4. **No service worker, no check.** Where the page has no registration (the Vite dev server, where
   `web/src/main.ts` registers none) or no `navigator.serviceWorker`, an open does nothing more than
   it does today.

## In scope

* Behaviors 1 to 4, in `web/src/`.
* An amendment line in blue-green-standup.md.

### Acceptance criteria

1. Every open of the event stream, the first and each reopen, asks the registration for an update
   once.
2. An update that rejects logs a warning and throws nothing, and the next open asks again.
3. With no registration, and again with no `navigator.serviceWorker`, an open asks nothing and
   throws nothing.
4. On a running stack, a page open on one build (a marker set on `window`), through `standup` of a
   second build with a different `SENSABLE_BUILD_REF` and `cutover` to it, reloads with no user
   action within 60 s of `cutover` returning: the marker is gone and the version stamp shows the
   second build's ref. A cutover between two colors running the same image leaves the marker in
   place 60 s after `cutover` returns.

## Out of scope

* A grace window serving both colors' assets. The precache already serves an open page's assets.
* A version check through the API, such as a build ref on `/api/v1/me`. The service worker already
  tells one build from another.
* Warning before the reload. Input not yet saved is lost, as it already is when a new worker takes
  over on its own; after this change that happens at every cutover to a new build, not only at a
  navigation.
* A page loaded with a hard reload, which bypasses the worker, so none controls it.
  `reloadOnServiceWorkerUpdate` takes the first worker to claim it for the initial claim and does
  not reload, so such a page stays on its build until the next new build or the next reload. A
  first visit is not this case: its worker claims it on activating (`clients.claim` in
  `web/src/sw.ts`), which arms the reload for the next build.
* A page frozen or suspended through the cutover (a backgrounded mobile tab, or the back-forward
  cache), which may not see its stream end. It checks at its next open.
* The time from the ingress switch to the reload: the stream's reopen (the native retry, or
  `reconnect()`'s 10 s loop), its resync, the new worker's install, then the reload. The old page's
  requests in that time fail or succeed as they do today.

## Deferred

None.

## Assumptions

* Criterion 4 is checked once against a running stack and recorded in the PR, not added to
  `make e2e`: an e2e test of it would build a second app image on every run, and the existing
  cutover test's probe page would lose its state to the reload.
* The check runs on every open, not only after a cutover. The page cannot tell a cutover from a
  network drop, and `update()` costs one `sw.js` request.
* The browser's own checks are as the W3C Service Workers spec words them (Register, Handle Fetch
  and Soft Update); this design does not depend on them.
* Criterion 4 was also checked once on 2026-12-19 in Playwright 1.65.2's Chromium 159, Firefox 159
  and WebKit 27.2, in a throwaway copy of the e2e stack (not committed): Chromium and WebKit in one
  run, Firefox in a second with certificate errors ignored, after it failed the first on the stack's
  CA (`SEC_ERROR_UNKNOWN_ISSUER`) with the CA installed through its `policies.json`. WebKit on Linux
  is not iOS Safari, and the installed iOS PWA is still untried. In all three, a cutover to the same
  build left the page alone for 60 s, and a cutover to a new build reloaded it 1.0 to 4.1 s after
  `cutover` returned (polled every 0.5 s), with no second reload in the 15 s after.
