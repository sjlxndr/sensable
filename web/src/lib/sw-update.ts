// SPDX-License-Identifier: Apache-2.0

/**
 * Reload the page once a newly activated service worker takes control, so a tab left open across
 * a deploy starts running the new version without a manual reload.
 *
 * A page that loads with no controller (a first visit, or a hard reload) is claimed by the
 * worker shortly after registration; that first `controllerchange` is the initial claim, not an
 * update, so it arms the guard instead of reloading. Every later change is a freshly deployed
 * worker taking over, and reloads once.
 */
export function reloadOnServiceWorkerUpdate(
  container: ServiceWorkerContainer,
  reload: () => void,
): void {
  let controlled = Boolean(container.controller);
  let reloaded = false;
  container.addEventListener('controllerchange', () => {
    if (reloaded) return;
    if (controlled) {
      reloaded = true;
      reload();
    } else {
      controlled = true;
    }
  });
}

/**
 * Ask the page's service worker registration whether the server has a new build. A new `sw.js`
 * installs and takes over, and `reloadOnServiceWorkerUpdate` reloads the page; the same one installs
 * nothing. Called on every open of the event stream, which a cutover ends and the page reopens
 * against the new color (docs/specs/client-follows-cutover.md). A failed check is only a warning:
 * the next open asks again.
 */
export async function checkForUpdate(container: ServiceWorkerContainer | undefined): Promise<void> {
  // undefined in a browser without service workers, though the DOM types say otherwise.
  if (!container) return;
  try {
    const registration = await container.getRegistration();
    await registration?.update();
  } catch (e) {
    console.warn('service worker update check failed', e);
  }
}
