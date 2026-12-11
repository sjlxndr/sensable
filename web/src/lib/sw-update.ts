// SPDX-License-Identifier: Apache-2.0

/**
 * Reload the page once a newly activated service worker takes control, so a tab left open across
 * a deploy starts running the new version without a manual reload. The first load of an
 * uncontrolled page is skipped: there the controller change is the initial claim, not an update.
 */
export function reloadOnServiceWorkerUpdate(
  container: ServiceWorkerContainer,
  reload: () => void,
): void {
  const hadController = Boolean(container.controller);
  let reloaded = false;
  container.addEventListener('controllerchange', () => {
    if (reloaded || !hadController) return;
    reloaded = true;
    reload();
  });
}
