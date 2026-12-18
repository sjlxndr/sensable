// SPDX-License-Identifier: Apache-2.0
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { defineTransport } from './transport';
import type { Device, Transport } from './types';
import { FakeEventSource } from '../testing/eventSource';

const open = () => FakeEventSource.all.filter((s) => s.readyState !== FakeEventSource.CLOSED);

const responses: Record<string, unknown> = {
  '/site': { transports: [] },
  '/me': { roles: ['viewer'], prefs: {} },
  '/alerts': [],
  '/devices?limit=500': { items: [], next_cursor: null },
  '/panels': [],
  '/commands': [],
  '/device-kinds': [],
};

// A throwaway transport's web code: it counts its loads and records the events it hears.
const probe = { loads: 0, heard: [] as unknown[] };
const transports = {
  probe: defineTransport({
    kind: 'probe',
    load: async () => void probe.loads++,
    events: { 'probe-event': (data) => void probe.heard.push(data) },
  }),
};
const entry = (over: Partial<Transport> = {}): Transport => ({
  kind: 'probe',
  title: 'Probe',
  experimental: false,
  capabilities: [],
  connected: true,
  upstream: null,
  facts: [],
  details: {},
  ...over,
});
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
  app.start(transports);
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
  probe.loads = 0;
  probe.heard = [];
  api.listeners.clear();
  api.calls.length = 0;
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

// docs/specs/designation-kinds.md, Behavior 12.
describe('device kinds', () => {
  afterEach(() => {
    responses['/device-kinds'] = [];
  });

  test('load with the site, and reload on the site event', async () => {
    responses['/device-kinds'] = [{ id: 'light', name: 'Light', used_by: 0 }];
    const app = await started();
    expect(app.kinds).toEqual([{ id: 'light', name: 'Light', used_by: 0 }]);
    responses['/device-kinds'] = [{ id: 'light', name: 'Lamp', used_by: 1 }];
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(app.kinds).toEqual([{ id: 'light', name: 'Lamp', used_by: 1 }]);
  });

  // After a cutover back, the older color has no /device-kinds (ADR-0032).
  test('a failed read leaves the page loaded and the rest of a reload done', async () => {
    pending['/device-kinds'] = () => Promise.reject(new Error('Not Found'));
    const app = await started();
    expect(app.error).toBeNull();
    expect(app.devicesLoaded).toBe(true);
    expect(app.kinds).toEqual([]);
    const before = api.calls.filter((p) => p === '/panels').length;
    FakeEventSource.all[0]!.emit('site', {});
    await vi.advanceTimersByTimeAsync(0);
    expect(api.calls.filter((p) => p === '/panels').length).toBe(before + 1);
  });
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

  // A device read sent before a live event and answered after it (#227).
  describe('a read in flight', () => {
    const device = (over: Partial<Device> = {}): Device => ({
      id: 'd1',
      transport: 'probe',
      friendly_name: 'd1',
      label: 'Plug',
      location: null,
      type: null,
      model: null,
      vendor: null,
      description: null,
      power_source: null,
      battery_powered: false,
      in_catalog: true,
      availability: 'online',
      last_seen: '2026-12-09T10:00:00Z',
      properties: [],
      state: { power: 5, voltage: 230 },
      stale_after: null,
      designation: null,
      card_properties: null,
      stored_label: null,
      firmware: null,
      ...over,
    });
    const page = (...items: Device[]) => ({ items, next_cursor: null });

    afterEach(() => {
      responses['/devices?limit=500'] = { items: [], next_cursor: null };
    });

    // Starts the page with `d1`, then holds a read the `catalog` event sends, which answers `answer`.
    async function reading(answer: Device[]) {
      responses['/devices?limit=500'] = page(device());
      const app = await started();
      const read = deferred();
      pending['/devices?limit=500'] = () => read.promise.then(() => page(...answer));
      FakeEventSource.all[0]!.emit('catalog', {});
      return { app, es: FakeEventSource.all[0]!, read };
    }

    test('keeps the readings and last seen of a state event, and the other readings', async () => {
      const { app, es, read } = await reading([device({ state: { power: 5, voltage: 231 } })]);
      es.emit('state', { device: 'd1', state: { power: 40 }, ts: '2026-12-09T10:05:00Z' });
      read.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices.d1!.state).toEqual({ power: 40, voltage: 231 });
      expect(app.devices.d1!.last_seen).toBe('2026-12-09T10:05:00Z');
    });

    test("keeps an availability event's state, and takes the read's label", async () => {
      const { app, es, read } = await reading([device({ label: 'Kettle' })]);
      es.emit('availability', { device: 'd1', state: 'offline' });
      read.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices.d1!.availability).toBe('offline');
      expect(app.devices.d1!.label).toBe('Kettle');
    });

    test("keeps a firmware event's status", async () => {
      const { app, es, read } = await reading([device()]);
      const firmware = { status: 'available', installed: '1', available: '2' };
      es.emit('firmware', { device: 'd1', firmware });
      read.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices.d1!.firmware).toEqual(firmware);
    });

    test('keeps an event that arrives between two pages of one read', async () => {
      responses['/devices?limit=500'] = page(device());
      const app = await started();
      const es = FakeEventSource.all[0]!;
      responses['/devices?limit=500'] = { items: [device()], next_cursor: 'c' };
      const second = deferred();
      pending['/devices?limit=500&cursor=c'] = () =>
        second.promise.then(() => page(device({ id: 'd2', friendly_name: 'd2' })));
      es.emit('catalog', {});
      await vi.advanceTimersByTimeAsync(0);
      expect(api.calls).toContain('/devices?limit=500&cursor=c');
      es.emit('availability', { device: 'd1', state: 'offline' });
      second.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices.d1!.availability).toBe('offline');
      expect(Object.keys(app.devices)).toEqual(['d1', 'd2']);
    });

    test('drops a device the read does not list, though an event changed it', async () => {
      const { app, es, read } = await reading([]);
      es.emit('availability', { device: 'd1', state: 'offline' });
      read.resolve();
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices).toEqual({});
    });

    test("a read sent after a state event takes the read's readings", async () => {
      responses['/devices?limit=500'] = page(device());
      const app = await started();
      const es = FakeEventSource.all[0]!;
      es.emit('state', { device: 'd1', state: { power: 40 }, ts: '2026-12-09T10:05:00Z' });
      responses['/devices?limit=500'] = page(device({ state: { power: 41, voltage: 230 } }));
      es.emit('catalog', {});
      await vi.advanceTimersByTimeAsync(0);
      expect(app.devices.d1!.state).toEqual({ power: 41, voltage: 230 });
    });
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
    pending['/site'] = () => site.promise.then(() => ({ transports: [] }));
    const { app } = await import('./state.svelte');
    app.start(transports);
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

// docs/specs/transports.md, criterion 36.
describe('transports', () => {
  const other = entry({ kind: 'other', title: 'Other', details: { kept: true } });

  afterEach(() => {
    responses['/site'] = { transports: [] };
  });

  test('a transport event replaces the entry of its kind whole, and leaves the others', async () => {
    responses['/site'] = { transports: [entry({ details: { open: true, end: 'x' } }), other] };
    const app = await started();
    const changed = entry({ connected: false, upstream: 'offline', details: { open: false } });
    FakeEventSource.all[0]!.emit('transport', changed);
    expect(app.site!.transports).toEqual([changed, other]);
  });

  test('a transport change before the stream first opens is read when it opens (#168)', async () => {
    responses['/site'] = { transports: [entry()] };
    const app = await started();
    // The transport changed after the first load, while no stream was listening for its event.
    responses['/site'] = { transports: [entry({ connected: false })] };
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.site!.transports[0]!.connected).toBe(false);
  });

  test("a transport event during the open's site read outlives that read (#190)", async () => {
    responses['/site'] = { transports: [entry({ details: { open: false } })] };
    const app = await started();
    const read = deferred();
    pending['/site'] = () =>
      read.promise.then(() => ({ transports: [entry({ details: { open: false } })] }));
    FakeEventSource.all[0]!.onopen!();
    const opened = entry({ details: { open: true } });
    FakeEventSource.all[0]!.emit('transport', opened);
    read.resolve(); // the read's answer was built before the event
    await vi.advanceTimersByTimeAsync(0);
    expect(app.site!.transports).toEqual([opened]);
  });

  test("a transport event during a reconnect's load outlives it", async () => {
    responses['/site'] = { transports: [entry({ details: { open: false } })] };
    const app = await started();
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    const panels = deferred();
    pending['/panels'] = () => panels.promise.then(() => []);
    pending['/site'] = () => Promise.resolve({ transports: [entry({ details: { open: false } })] });
    FakeEventSource.all[0]!.onopen!(); // a reconnect: load() reads /site with three others
    await vi.advanceTimersByTimeAsync(0); // /site has answered; /panels has not
    const opened = entry({ details: { open: true } });
    FakeEventSource.all[0]!.emit('transport', opened);
    panels.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.site!.transports).toEqual([opened]);
  });

  test("a transport event during a site event's read outlives that read", async () => {
    responses['/site'] = { transports: [entry({ details: { open: false } })] };
    const app = await started();
    const read = deferred();
    pending['/site'] = () =>
      read.promise.then(() => ({ transports: [entry({ details: { open: false } })] }));
    FakeEventSource.all[0]!.emit('site', {});
    const opened = entry({ details: { open: true } });
    FakeEventSource.all[0]!.emit('transport', opened);
    read.resolve();
    await vi.advanceTimersByTimeAsync(0);
    expect(app.site!.transports).toEqual([opened]);
  });

  test('an enabled transport loads on load, when the stream first opens, and on each reconnect', async () => {
    responses['/site'] = { transports: [entry()] };
    await started();
    expect(probe.loads).toBe(1);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(probe.loads).toBe(2);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(probe.loads).toBe(3);
  });

  test('an enabled transport hears its own events', async () => {
    responses['/site'] = { transports: [entry()] };
    await started();
    FakeEventSource.all[0]!.emit('probe-event', { n: 1 });
    expect(probe.heard).toEqual([{ n: 1 }]);
  });

  test('a transport that is not enabled neither loads nor hears its events', async () => {
    responses['/site'] = { transports: [other] };
    await started();
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    FakeEventSource.all[0]!.emit('probe-event', { n: 1 });
    expect(probe.loads).toBe(0);
    expect(probe.heard).toEqual([]);
  });

  test("finds a device's transport, and a capability only on an enabled transport", async () => {
    responses['/site'] = { transports: [entry({ capabilities: ['rename'] })] };
    const app = await started();
    const device = (transport: string) => ({ transport }) as Parameters<typeof app.can>[0];
    expect(app.transportOf(device('probe'))?.title).toBe('Probe');
    expect(app.transportModuleOf(device('probe'))).toBe(transports.probe);
    expect(app.can(device('probe'), 'rename')).toBe(true);
    expect(app.can(device('probe'), 'remove')).toBe(false);
    expect(app.transportOf(device('other'))).toBeUndefined();
    expect(app.transportModuleOf(device('other'))).toBeUndefined();
    expect(app.can(device('other'), 'rename')).toBe(false);
  });
});

describe('site events', () => {
  test('a site event reloads the site and the device list', async () => {
    responses['/site'] = { transports: [], locations_source: 'config', locations: [] };
    const app = await started();
    responses['/site'] = {
      transports: [],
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
    responses['/site'] = { transports: [] };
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

  // docs/specs/reads-and-live-events.md, Behaviors 2 and 3.
  test('a command event during a read outlives that read', async () => {
    const app = await started();
    const read = deferred();
    pending['/commands'] = () => read.promise.then(() => []);
    const reading = app.loadCommands();
    FakeEventSource.all[0]!.emit('command', intent());
    read.resolve(); // the read's answer was built before the intent existed
    await reading;
    expect(app.commands.c1?.status).toBe('pending');
  });

  test('a read sent after an intent changed and not listing it drops it', async () => {
    const app = await started();
    FakeEventSource.all[0]!.emit('command', intent());
    await app.loadCommands();
    expect(app.commands.c1).toBeUndefined();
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

// docs/specs/firmware-updates.md, Behaviors 12, 20 and 22.
describe('firmware', () => {
  const req = (over: Record<string, unknown> = {}) => ({
    id: 'f1',
    device: 'd',
    action: 'update',
    status: 'pending',
    created: '2026-12-09T10:00:00Z',
    deadline: '2026-12-09T13:00:00Z',
    ended: null,
    update_available: null,
    ...over,
  });
  const reads = () => api.calls.filter((c) => c === '/firmware/requests').length;
  const asAdmin = () => {
    pending['/me'] = () => Promise.resolve({ roles: ['admin'], prefs: {} });
  };

  test('an admin reads the requests on load, when the stream first opens, and on each reconnect', async () => {
    asAdmin();
    pending['/firmware/requests'] = () => Promise.resolve([req()]);
    const app = await started();
    expect(reads()).toBe(1);
    expect(app.firmwareRequests.f1?.status).toBe('pending');
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(2);
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(3);
  });

  test('nobody else reads them', async () => {
    await started();
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(0);
  });

  test('a read keeps only what it lists', async () => {
    asAdmin();
    pending['/firmware/requests'] = () => Promise.resolve([req()]);
    const app = await started();
    app.firmwareRequests = { ...app.firmwareRequests, gone: req({ id: 'gone' }) as never };
    FakeEventSource.all[0]!.onopen?.();
    await vi.advanceTimersByTimeAsync(0);
    expect(Object.keys(app.firmwareRequests)).toEqual(['f1']);
  });

  // docs/specs/reads-and-live-events.md, Behaviors 2 to 4.
  test('a request event during a read outlives that read', async () => {
    asAdmin();
    pending['/firmware/requests'] = () => Promise.resolve([]);
    const app = await started();
    const read = deferred();
    pending['/firmware/requests'] = () => read.promise.then(() => []);
    const reading = app.loadFirmware();
    FakeEventSource.all[0]!.emit('firmware-request', req());
    read.resolve();
    await reading;
    expect(app.firmwareRequests.f1?.status).toBe('pending');
  });

  test('a read sent after a change and not listing it drops it', async () => {
    asAdmin();
    pending['/firmware/requests'] = () => Promise.resolve([]);
    const app = await started();
    FakeEventSource.all[0]!.emit('firmware-request', req());
    await app.loadFirmware();
    expect(app.firmwareRequests.f1).toBeUndefined();
  });

  test('events merge by id, and an error ending reads the list again for its text', async () => {
    asAdmin();
    pending['/firmware/requests'] = () => Promise.resolve([]);
    const app = await started();
    const es = FakeEventSource.all[0]!;
    es.emit('firmware-request', req());
    expect(app.firmwareRequests.f1?.status).toBe('pending');
    const ended = { status: 'error', deadline: null, ended: '2026-12-09T10:05:00Z' };
    pending['/firmware/requests'] = () => Promise.resolve([req({ ...ended, error: 'no answer' })]);
    es.emit('firmware-request', req(ended));
    expect(app.firmwareRequests.f1?.status).toBe('error');
    await vi.advanceTimersByTimeAsync(0);
    expect(reads()).toBe(2);
    expect(app.firmwareRequests.f1?.error).toBe('no answer');
    // A late pending copy does not undo the ending.
    es.emit('firmware-request', req());
    expect(app.firmwareRequests.f1?.status).toBe('error');
  });

  test('a firmware event changes the device it names', async () => {
    pending['/devices?limit=500'] = () =>
      Promise.resolve({ items: [{ id: 'd', firmware: null, state: {} }], next_cursor: null });
    const app = await started();
    const status = { state: 'updating', progress: 40 };
    FakeEventSource.all[0]!.emit('firmware', { device: 'd', firmware: status });
    expect(app.devices.d?.firmware).toEqual(status);
    FakeEventSource.all[0]!.emit('firmware', { device: 'd', firmware: null });
    expect(app.devices.d?.firmware).toBeNull();
  });
});

// docs/specs/client-follows-cutover.md: every open of the event stream asks the service worker
// registration for an update, so a page left open across a cutover finds the new build.
describe('service worker update check', () => {
  // Mirrors ServiceWorkerContainer.getRegistration(), which resolves undefined when the page has no
  // registration, and ServiceWorkerRegistration.update(), which resolves with the registration.
  function withWorker(update: () => Promise<unknown>, registered = true) {
    const registration = { update: vi.fn(update) };
    vi.stubGlobal('navigator', {
      onLine: true,
      serviceWorker: {
        getRegistration: vi.fn(async () => (registered ? registration : undefined)),
      },
    });
    return registration;
  }

  test('the first open and every reopen ask for an update once', async () => {
    const reg = withWorker(async () => reg);
    await started();
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(reg.update).toHaveBeenCalledTimes(1);
    FakeEventSource.all[0]!.onopen!(); // the stream came back, as after a cutover
    await vi.advanceTimersByTimeAsync(0);
    expect(reg.update).toHaveBeenCalledTimes(2);
  });

  test('a rejected update is a warning, and the next open asks again', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const reg = withWorker(() => Promise.reject(new TypeError('Failed to update: 503')));
    const app = await started();
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(warn).toHaveBeenCalledTimes(1);
    expect(app.live).toBe('live');
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(reg.update).toHaveBeenCalledTimes(2);
    warn.mockRestore();
  });

  test('with no registration an open asks nothing and throws nothing', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const reg = withWorker(async () => reg, false);
    const app = await started();
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(navigator.serviceWorker.getRegistration).toHaveBeenCalledTimes(1);
    expect(reg.update).not.toHaveBeenCalled();
    expect(warn).not.toHaveBeenCalled(); // nothing failed and was swallowed
    expect(app.live).toBe('live');
    warn.mockRestore();
  });

  test('with no navigator.serviceWorker an open asks nothing and throws nothing', async () => {
    // beforeEach's navigator has no serviceWorker, as in a browser without service workers.
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    const app = await started();
    expect('serviceWorker' in navigator).toBe(false);
    FakeEventSource.all[0]!.onopen!();
    await vi.advanceTimersByTimeAsync(0);
    expect(warn).not.toHaveBeenCalled(); // nothing failed and was swallowed
    expect(app.live).toBe('live');
    warn.mockRestore();
  });
});
