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
  listeners: Record<string, (ev: { data: string }) => void> = {};
  addEventListener(type: string, fn: (ev: { data: string }) => void): void {
    this.listeners[type] = fn;
  }
  /** The server sent an event on this stream. */
  emit(type: string, data: unknown): void {
    this.listeners[type]?.({ data: JSON.stringify(data) });
  }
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
  '/panels': [],
  '/commands': [],
  '/maintenance': [],
};
// Per-path overrides, so a test can hold a request in flight or make it fail.
let pending: Record<string, () => Promise<unknown>> = {};
const api = vi.hoisted(() => {
  class SessionExpired extends Error {}
  return { SessionExpired, listeners: new Set<() => void>(), calls: [] as string[] };
});
vi.mock('./api', () => ({
  ApiError: class extends Error {},
  SessionExpired: api.SessionExpired,
  onSessionExpired: (fn: () => void) => {
    api.listeners.add(fn);
    return () => api.listeners.delete(fn);
  },
  get: (path: string) => {
    api.calls.push(path);
    return pending[path]?.() ?? Promise.resolve(responses[path]);
  },
}));
// What the real client does on a 401: tell the listeners, then throw.
function expired(): Promise<never> {
  api.listeners.forEach((fn) => fn());
  return Promise.reject(new api.SessionExpired('session expired'));
}

function deferred() {
  let resolve!: () => void;
  const promise = new Promise<void>((res) => (resolve = res));
  return { promise, resolve };
}

// The dark color scheme query's MediaQueryList: its `change` event is the system switching scheme.
let scheme: EventTarget;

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
  scheme = new EventTarget();
  vi.stubGlobal('matchMedia', (query: string) => {
    expect(query).toBe('(prefers-color-scheme: dark)');
    return scheme;
  });
  FakeEventSource.all = [];
  pending = {};
  api.listeners.clear();
  api.calls.length = 0;
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the device list', () => {
  test('records that it has loaded once it arrives', async () => {
    const { app } = await import('./state.svelte');
    const held = deferred();
    pending['/devices?limit=500'] = () => held.promise.then(() => responses['/devices?limit=500']);
    const loading = app.loadDevices();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.devicesLoaded).toBe(false);
    held.resolve();
    await loading;
    expect(app.devicesLoaded).toBe(true);
  });
});

describe('the color scheme', () => {
  test('counts each change of the system color scheme (issue #97)', async () => {
    const app = await started();
    expect(app.scheme).toBe(0);
    scheme.dispatchEvent(new Event('change'));
    scheme.dispatchEvent(new Event('change'));
    expect(app.scheme).toBe(2);
  });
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

  test('stops reconnecting once the session has expired', async () => {
    await started();
    pending['/me'] = expired;
    FakeEventSource.all[0]!.fail();
    await vi.advanceTimersByTimeAsync(60_000);
    becomeVisible();
    await vi.advanceTimersByTimeAsync(0);
    // The first load's check, then the reconnect's, which found the session expired.
    expect(api.calls.filter((p) => p === '/me')).toHaveLength(2);
    expect(FakeEventSource.all).toHaveLength(1);
  });

  test('reports the stream as signed out once the session has expired', async () => {
    const app = await started();
    pending['/me'] = expired;
    FakeEventSource.all[0]!.fail();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.live).toBe('expired');
  });
});

describe('bridge and pairing events', () => {
  test('a bridge event updates the bridge without dropping what it leaves out', async () => {
    responses['/site'] = { bridge: { state: 'online', mqtt_connected: true, permit_join: false } };
    const app = await started();
    FakeEventSource.all[0]!.emit('bridge', {
      state: 'online',
      permit_join: true,
      permit_join_end: '2026-11-28T12:02:00+00:00',
    });
    expect(app.site!.bridge).toMatchObject({
      mqtt_connected: true,
      permit_join: true,
      permit_join_end: '2026-11-28T12:02:00+00:00',
    });
    responses['/site'] = {};
  });

  test('a bridge change before the stream first opens is read when it opens (#168)', async () => {
    responses['/site'] = { bridge: { state: 'online', permit_join: false } };
    const app = await started();
    // Joining opened after the first load, while no stream was listening for its event.
    responses['/site'] = { bridge: { state: 'online', permit_join: true } };
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.site!.bridge).toMatchObject({ permit_join: true });
    responses['/site'] = {};
  });

  test('pairing events build the join list', async () => {
    const app = await started();
    FakeEventSource.all[0]!.emit('pairing', { type: 'device_joined', device: 'zigbee:0x1' });
    expect(app.joins).toEqual([{ device: 'zigbee:0x1', status: 'joined' }]);
  });
});

describe('site events', () => {
  test('a site event reloads the site and the device list', async () => {
    responses['/site'] = { locations_source: 'config', locations: [] };
    const app = await started();
    responses['/site'] = {
      locations_source: 'database',
      locations: [{ id: 'shed', name: 'Shed', parent: null }],
    };
    api.calls.length = 0;
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls).toEqual(
      expect.arrayContaining(['/site', '/devices?limit=500', '/panels', '/alerts']),
    );
    expect(app.site!.locations_source).toBe('database');
    expect(app.site!.locations.map((l) => l.id)).toEqual(['shed']);
    responses['/site'] = {};
  });

  test('a site event reloads /me, so new default preferences apply', async () => {
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    const app = await started();
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'dark' } } };
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(app.me!.prefs.display.theme).toBe('dark');
    responses['/me'] = { roles: ['viewer'], prefs: {} };
  });

  test('a /me reload that began before a preference edit is not applied', async () => {
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    const app = await started();
    const held = deferred();
    pending['/me'] = async () => {
      await held.promise;
      return { roles: ['viewer'], prefs: { display: { theme: 'light' } } };
    };
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    app.editPrefs({ display: { theme: 'dark' } });
    app.prefsSaved();
    held.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.me!.prefs.display.theme).toBe('dark');
    responses['/me'] = { roles: ['viewer'], prefs: {} };
  });

  test('a /me reload answered while a preference save is in flight is not applied', async () => {
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    const app = await started();
    // A new object per answer, as each fetch parses one; the app holds the first.
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    app.editPrefs({ display: { theme: 'dark' } });
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(app.me!.prefs.display.theme).toBe('dark');
    app.prefsSaved();
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'light' } } };
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(app.me!.prefs.display.theme).toBe('light');
    responses['/me'] = { roles: ['viewer'], prefs: {} };
  });

  test('a /me reload sent while a save is in flight is not applied after the save ends', async () => {
    responses['/me'] = { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    const app = await started();
    app.editPrefs({ display: { theme: 'dark' } });
    const held = deferred();
    pending['/me'] = async () => {
      await held.promise;
      return { roles: ['viewer'], prefs: { display: { theme: 'system' } } };
    };
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    app.prefsSaved();
    held.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.me!.prefs.display.theme).toBe('dark');
    responses['/me'] = { roles: ['viewer'], prefs: {} };
  });
});

describe('alert events', () => {
  test('an alert-ack event reads the alerts again', async () => {
    await started();
    api.calls.length = 0;
    FakeEventSource.all[0]!.emit('alert-ack', { rule_id: 'r', device_id: 'd' });
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls).toEqual(['/alerts']);
  });
});

describe('panels', () => {
  const heater = { kind: 'probe', id: 'heater', location_id: 'greenhouse', title: 'Heater' };

  test('the first load reads the panels', async () => {
    responses['/panels'] = [heater];
    const app = await started();
    expect(app.panels.map((p) => p.id)).toEqual(['heater']);
    responses['/panels'] = [];
  });

  test('a site event replaces the panels', async () => {
    const app = await started();
    const before = app.panels;
    responses['/panels'] = [heater];
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(app.panels).not.toBe(before);
    expect(app.panels.map((p) => p.id)).toEqual(['heater']);
    responses['/panels'] = [];
  });

  test('a catalog event reloads the panels, whose availability follows the device list', async () => {
    const app = await started();
    responses['/panels'] = [{ ...heater, available: false }];
    api.calls.length = 0;
    FakeEventSource.all[0]!.emit('catalog', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls).toEqual(['/devices?limit=500', '/panels']);
    expect(app.panels[0]?.available).toBe(false);
    responses['/panels'] = [];
  });
});

describe('tracked commands', () => {
  const intent = (over: Record<string, unknown> = {}) => ({
    id: 'c1',
    device: 'plug',
    property: 'state',
    value: 'OFF',
    status: 'pending',
    sends: 1,
    max_sends: 3,
    created: '2026-12-03T10:00:00Z',
    deadline: '2026-12-03T10:00:15Z',
    ended: null,
    ...over,
  });

  test('reads them on load, when the stream first opens, and on each reconnect', async () => {
    await started();
    const reads = () => api.calls.filter((c) => c === '/commands').length;
    expect(reads()).toBe(1);
    // A command event published before the stream opened was missed.
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(2);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(3);
  });

  test('holds the latest remote-setting request per device setting', async () => {
    // docs/specs/remote-settings.md, Behavior 8.
    const app = await started();
    const es = FakeEventSource.all[0]!;
    const r = {
      id: 'r1',
      device: 'd',
      key: 'k',
      value: 1,
      status: 'pending',
      sends: 1,
      made_at: '2026-12-06T11:00:00Z',
      ended_at: null,
    };
    es.emit('remote-setting', r);
    expect(app.remoteRequests['d k']?.id).toBe('r1');
    es.emit('remote-setting', { ...r, id: 'r2', made_at: '2026-12-06T11:05:00Z' });
    es.emit('remote-setting', { ...r, status: 'replaced', ended_at: '2026-12-06T11:05:00Z' });
    expect(app.remoteRequests['d k']?.id).toBe('r2');
  });

  test('applies command events by id, an ended copy winning over a later pending one', async () => {
    const app = await started();
    const es = FakeEventSource.all[0]!;
    es.emit('command', intent());
    expect(app.commands.c1?.status).toBe('pending');
    es.emit('command', intent({ sends: 2 }));
    expect(app.commands.c1?.sends).toBe(2);
    es.emit(
      'command',
      intent({ status: 'applied', deadline: null, ended: '2026-12-03T10:00:20Z' }),
    );
    es.emit('command', intent({ sends: 3 }));
    expect(app.commands.c1?.status).toBe('applied');
  });

  test('a read keeps an ended copy an event already brought', async () => {
    const app = await started();
    FakeEventSource.all[0]!.emit(
      'command',
      intent({ status: 'applied', deadline: null, ended: '2026-12-03T10:00:20Z' }),
    );
    responses['/commands'] = [intent()];
    try {
      await app.loadCommands();
    } finally {
      responses['/commands'] = [];
    }
    expect(app.commands.c1?.status).toBe('applied');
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
  const reads = () => api.calls.filter((c) => c === '/maintenance').length;
  const asAdmin = () => (responses['/me'] = { roles: ['admin'], prefs: {} });

  afterEach(() => {
    responses['/me'] = { roles: ['viewer'], prefs: {} };
    responses['/maintenance'] = [];
  });

  test('an admin reads them on load, when the stream first opens, and on each reconnect', async () => {
    asAdmin();
    await started();
    expect(reads()).toBe(1);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(2);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(3);
  });

  test.each([['viewer'], ['operator']])('a %s never reads them', async (role) => {
    responses['/me'] = { roles: [role], prefs: {} };
    const app = await started();
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(0);
    // Nor holds what the stream brings.
    FakeEventSource.all[0]!.emit('maintenance', event(request()));
    expect(app.maintenance).toEqual({});
  });

  test('applies events by id, an ended copy winning over a later pending one', async () => {
    asAdmin();
    const app = await started();
    const es = FakeEventSource.all[0]!;
    const pending = event(request());
    es.emit('maintenance', pending);
    expect(app.maintenance.m1?.status).toBe('pending');
    es.emit('maintenance', {
      ...pending,
      status: 'ok',
      deadline: null,
      ended: '2026-12-03T10:00:02Z',
    });
    es.emit('maintenance', pending);
    expect(app.maintenance.m1?.status).toBe('ok');
  });

  test('an error event reads them again, and the text the read carries is kept', async () => {
    asAdmin();
    const app = await started();
    const failed = request({ status: 'error', deadline: null, ended: '2026-12-03T10:00:02Z' });
    responses['/maintenance'] = [{ ...failed, error: 'Interview failed' }];
    const before = reads();
    const copy = event(failed);
    FakeEventSource.all[0]!.emit('maintenance', copy);
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(before + 1);
    expect(app.maintenance.m1?.error).toBe('Interview failed');
    // An event without the text, arriving after the read, keeps it.
    FakeEventSource.all[0]!.emit('maintenance', copy);
    expect(app.maintenance.m1?.error).toBe('Interview failed');
  });

  test('an ok event does not read them again', async () => {
    asAdmin();
    await started();
    const before = reads();
    const copy = event(
      request({
        status: 'ok',
        deadline: null,
        ended: '2026-12-03T10:00:02Z',
      }),
    );
    FakeEventSource.all[0]!.emit('maintenance', copy);
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(before);
  });

  test('a read keeps only the requests it lists', async () => {
    asAdmin();
    const app = await started();
    FakeEventSource.all[0]!.emit('maintenance', request());
    expect(app.maintenance.m1).toBeTruthy();
    await app.loadMaintenance();
    expect(app.maintenance).toEqual({});
  });
});

// docs/specs/app-name.md, Behavior 4.
describe("the app's own name", () => {
  test('is Sensable before the site has loaded, then the site answer', async () => {
    const { app } = await import('./state.svelte');
    app.site = null;
    expect(app.appName).toBe('Sensable');
    app.site = { app_name: 'Garden Sense' } as unknown as typeof app.site;
    expect(app.appName).toBe('Garden Sense');
    app.site = null;
  });
});
