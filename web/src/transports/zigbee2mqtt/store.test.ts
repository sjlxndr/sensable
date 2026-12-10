// SPDX-License-Identifier: Apache-2.0
// The transport's live events and reads, through the core's live stream.
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { FakeEventSource } from '../../testing/eventSource';

const MAINTENANCE = '/transports/zigbee2mqtt/maintenance';
const ZIGBEE2MQTT = {
  kind: 'zigbee2mqtt',
  title: 'Zigbee2MQTT',
  experimental: false,
  capabilities: ['pairing', 'maintenance'],
  connected: true,
  upstream: 'online',
  facts: [],
  details: { permit_join: false, permit_join_end: null },
};

const responses: Record<string, unknown> = {};
const api = vi.hoisted(() => ({ calls: [] as string[] }));
vi.mock('../../lib/api', () => ({
  ApiError: class extends Error {},
  SessionExpired: class extends Error {},
  onSessionExpired: () => () => {},
  get: (path: string) => {
    api.calls.push(path);
    return Promise.resolve(responses[path]);
  },
}));

/** The core and this transport, each module fresh, started as main.ts starts them. */
async function started() {
  const { app } = await import('../../lib/state.svelte');
  const { default: zigbee2mqtt } = await import('./index');
  const { zigbee2mqtt: store } = await import('./store.svelte');
  app.start({ zigbee2mqtt });
  await vi.advanceTimersByTimeAsync(0);
  return { app, store, es: FakeEventSource.all[0]! };
}

beforeEach(() => {
  vi.useFakeTimers();
  vi.resetModules();
  vi.stubGlobal('EventSource', FakeEventSource);
  vi.stubGlobal('document', Object.assign(new EventTarget(), { visibilityState: 'visible' }));
  vi.stubGlobal('navigator', { onLine: true });
  vi.stubGlobal('matchMedia', () => new EventTarget());
  FakeEventSource.all = [];
  api.calls.length = 0;
  Object.assign(responses, {
    '/site': { transports: [ZIGBEE2MQTT] },
    '/me': { roles: ['viewer'], prefs: {} },
    '/alerts': [],
    '/devices?limit=500': { items: [], next_cursor: null },
    '/panels': [],
    '/commands': [],
    [MAINTENANCE]: [],
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('pairing events', () => {
  test('build the join list', async () => {
    const { es, store } = await started();
    es.emit('pairing', { type: 'device_joined', device: 'zigbee:0x1' });
    expect(store.joins).toEqual([{ device: 'zigbee:0x1', status: 'joined' }]);
  });

  test('are not heard while the transport is not enabled', async () => {
    responses['/site'] = { transports: [] };
    const { es, store } = await started();
    es.emit('pairing', { type: 'device_joined', device: 'zigbee:0x1' });
    expect(store.joins).toEqual([]);
  });
});

// docs/specs/maintenance-tracking.md, Behavior 14.
describe('maintenance requests', () => {
  const request = (over: Record<string, unknown> = {}) => ({
    id: 'm1',
    device: 'plug',
    action: 'interview',
    status: 'pending',
    created: '2026-12-03T10:00:00Z',
    deadline: '2026-12-03T10:10:00Z',
    ended: null,
    error: null,
    ...over,
  });
  /** The event's copy: the `maintenance` event carries no `error` field. */
  const event = (r: Record<string, unknown>) => {
    const copy = { ...r };
    delete copy.error;
    return copy;
  };
  const reads = () => api.calls.filter((c) => c === MAINTENANCE).length;
  const asAdmin = () => (responses['/me'] = { roles: ['admin'], prefs: {} });

  test('an admin reads them on load, when the stream first opens, and on each reconnect', async () => {
    asAdmin();
    const { es } = await started();
    expect(reads()).toBe(1);
    es.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(2);
    es.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(3);
  });

  test('an admin never reads them while the transport is not enabled', async () => {
    asAdmin();
    responses['/site'] = { transports: [] };
    const { es, store } = await started();
    es.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(0);
    es.emit('maintenance', event(request()));
    expect(store.maintenance).toEqual({});
  });

  test.each([['viewer'], ['operator']])('a %s never reads them', async (role) => {
    responses['/me'] = { roles: [role], prefs: {} };
    const { es, store } = await started();
    es.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    es.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(0);
    // Nor holds what the stream brings.
    es.emit('maintenance', event(request()));
    expect(store.maintenance).toEqual({});
  });

  test('applies events by id, an ended copy winning over a later pending one', async () => {
    asAdmin();
    const { es, store } = await started();
    const pending = event(request());
    es.emit('maintenance', pending);
    expect(store.maintenance.m1?.status).toBe('pending');
    es.emit('maintenance', {
      ...pending,
      status: 'ok',
      deadline: null,
      ended: '2026-12-03T10:00:02Z',
    });
    es.emit('maintenance', pending);
    expect(store.maintenance.m1?.status).toBe('ok');
  });

  test('an error event reads them again, and the text the read carries is kept', async () => {
    asAdmin();
    const { es, store } = await started();
    const failed = request({ status: 'error', deadline: null, ended: '2026-12-03T10:00:02Z' });
    responses[MAINTENANCE] = [{ ...failed, error: 'Interview failed' }];
    const before = reads();
    const copy = event(failed);
    es.emit('maintenance', copy);
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(before + 1);
    expect(store.maintenance.m1?.error).toBe('Interview failed');
    // An event without the text, arriving after the read, keeps it.
    es.emit('maintenance', copy);
    expect(store.maintenance.m1?.error).toBe('Interview failed');
  });

  test('an ok event does not read them again', async () => {
    asAdmin();
    const { es } = await started();
    const before = reads();
    es.emit(
      'maintenance',
      event(request({ status: 'ok', deadline: null, ended: '2026-12-03T10:00:02Z' })),
    );
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(before);
  });

  test('a request an event brings while a read is in flight outlives that read', async () => {
    asAdmin();
    const { es, store } = await started();
    let answer: (v: unknown) => void = () => {};
    responses[MAINTENANCE] = new Promise((done) => (answer = done));
    const read = store.load();
    es.emit('maintenance', event(request({ id: 'm2' })));
    answer([]); // built before m2 existed
    await read;
    expect(store.maintenance.m2?.status).toBe('pending');
  });

  test('a read keeps only the requests it lists', async () => {
    asAdmin();
    const { es, store } = await started();
    es.emit('maintenance', request());
    expect(store.maintenance.m1).toBeTruthy();
    await store.load();
    expect(store.maintenance).toEqual({});
  });
});
