// SPDX-License-Identifier: Apache-2.0
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';

// Stands in for the browser's EventSource: records every stream the app creates and whether it
// was closed. A closed stream fires nothing further, as in the browser.
class FakeEventSource {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSED = 2;
  static all: FakeEventSource[] = [];
  readyState = FakeEventSource.CONNECTING;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(readonly url: string) {
    FakeEventSource.all.push(this);
  }
  addEventListener(): void {}
  close(): void {
    this.readyState = FakeEventSource.CLOSED;
  }
  /** The server refused the stream: the browser gives up on it and reports CLOSED. */
  fail(): void {
    if (this.readyState === FakeEventSource.CLOSED) return;
    this.readyState = FakeEventSource.CLOSED;
    this.onerror?.();
  }
}
const open = () => FakeEventSource.all.filter((s) => s.readyState !== FakeEventSource.CLOSED);

const responses: Record<string, unknown> = {
  '/site': {},
  '/me': { roles: ['viewer'], prefs: {} },
  '/alerts': [],
  '/devices?limit=500': { items: [], next_cursor: null },
};
// Per-path overrides, so a test can hold a request in flight or make it fail.
let pending: Record<string, () => Promise<unknown>> = {};
vi.mock('./api', () => ({
  ApiError: class extends Error {},
  SessionExpired: class extends Error {},
  onSessionExpired: () => {},
  get: (path: string) => pending[path]?.() ?? Promise.resolve(responses[path]),
}));

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((res) => (resolve = res));
  return { promise, resolve };
}

// A fresh document per test: an earlier test's app would otherwise still hear its events.
let doc: EventTarget;
const becomeVisible = () => doc.dispatchEvent(new Event('visibilitychange'));

async function started() {
  const { app } = await import('./state.svelte');
  app.start();
  await vi.advanceTimersByTimeAsync(0);
  return app;
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.stubGlobal('EventSource', FakeEventSource);
  doc = Object.assign(new EventTarget(), { visibilityState: 'visible' });
  vi.stubGlobal('document', doc);
  vi.stubGlobal('navigator', { onLine: true });
  FakeEventSource.all = [];
  pending = {};
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the live stream', () => {
  test('opens one stream on start', async () => {
    await started();
    expect(open()).toHaveLength(1);
  });

  test('reconnects once when the tab becomes visible during a reconnect', async () => {
    await started();
    const me = deferred();
    pending['/me'] = () => me.promise;
    FakeEventSource.all[0]!.fail();
    becomeVisible();
    me.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(FakeEventSource.all).toHaveLength(2);
    expect(open()).toHaveLength(1);
  });

  test('reconnects once when the tab becomes visible while a retry is waiting', async () => {
    await started();
    pending['/me'] = () => Promise.reject(new Error('down'));
    FakeEventSource.all[0]!.fail();
    await vi.advanceTimersByTimeAsync(0);
    becomeVisible();
    await vi.advanceTimersByTimeAsync(0);
    delete pending['/me'];
    await vi.advanceTimersByTimeAsync(30_000);
    // The first stream, then one reconnect.
    expect(FakeEventSource.all).toHaveLength(2);
    expect(open()).toHaveLength(1);
  });

  test('stays one stream when the tab becomes visible before the first load finishes', async () => {
    const site = deferred();
    pending['/site'] = () => site.promise.then(() => ({}));
    const { app } = await import('./state.svelte');
    app.start();
    becomeVisible();
    await vi.advanceTimersByTimeAsync(0);
    site.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(open()).toHaveLength(1);
  });
});
