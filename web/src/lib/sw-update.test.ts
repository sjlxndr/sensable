// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it, vi } from 'vitest';
import { reloadOnServiceWorkerUpdate } from './sw-update';

function fakeContainer(controller: unknown) {
  const listeners: Array<() => void> = [];
  return {
    controller,
    addEventListener(type: string, cb: () => void) {
      if (type === 'controllerchange') listeners.push(cb);
    },
    fire() {
      for (const cb of listeners) cb();
    },
  };
}

describe('reloadOnServiceWorkerUpdate', () => {
  it('reloads when a new worker takes control of an already-controlled page', () => {
    const reload = vi.fn();
    const c = fakeContainer({});
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.fire();
    expect(reload).toHaveBeenCalledTimes(1);
  });

  it('does not reload on the first load of an uncontrolled page', () => {
    const reload = vi.fn();
    const c = fakeContainer(null);
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.fire(); // the initial clients.claim(), not an update
    expect(reload).not.toHaveBeenCalled();
  });

  it('reloads at most once when control changes repeatedly', () => {
    const reload = vi.fn();
    const c = fakeContainer({});
    reloadOnServiceWorkerUpdate(c as unknown as ServiceWorkerContainer, reload);
    c.fire();
    c.fire();
    expect(reload).toHaveBeenCalledTimes(1);
  });
});
