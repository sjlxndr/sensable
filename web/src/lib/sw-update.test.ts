// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it, vi } from 'vitest';
import { reloadOnServiceWorkerUpdate } from './sw-update';

// Mirrors ServiceWorkerContainer: `controller` is the active worker (null when none), and it
// changes to the new worker just before `controllerchange` fires. `takeControl` reproduces that
// order so a test can walk a page through claim-then-deploy.
function fakeContainer(controller: unknown) {
  const listeners: Array<() => void> = [];
  return {
    controller,
    addEventListener(type: string, cb: () => void) {
      if (type === 'controllerchange') listeners.push(cb);
    },
    takeControl(next: unknown) {
      this.controller = next;
      for (const cb of listeners) cb();
    },
  };
}

describe('reloadOnServiceWorkerUpdate', () => {
  it('reloads when a new worker takes control of an already-controlled page', () => {
    const reload = vi.fn();
    const c = fakeContainer({ id: 'a' });
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.takeControl({ id: 'b' });
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload on the initial claim of an uncontrolled page', () => {
    const reload = vi.fn();
    const c = fakeContainer(null);
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.takeControl({ id: 'a' }); // the first worker claiming the page, not an update
    expect(reload).not.toHaveBeenCalled();
  });

  it('reloads a page that started uncontrolled when a later worker takes over', () => {
    const reload = vi.fn();
    const c = fakeContainer(null);
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.takeControl({ id: 'a' }); // initial claim: arms the guard, no reload
    c.takeControl({ id: 'b' }); // a later deploy's worker: reload
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('reloads at most once when control changes repeatedly', () => {
    const reload = vi.fn();
    const c = fakeContainer({ id: 'a' });
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.takeControl({ id: 'b' });
    c.takeControl({ id: 'c' });
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
