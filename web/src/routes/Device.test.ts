// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import type { DesignationType } from '../designations/kind';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Property, Series, Site } from '../lib/types';
import type { ProbeDesignation, ProbeKindedDesignation } from '../testing/probes';
import { probeTransport, transportEntry } from '../testing/transports';
import DevicePage from './Device.svelte';

vi.mock('../designations/registry', async () => ({
  DESIGNATION_TYPES: {
    probe_type: (await import('../testing/probes')).probeType,
    probe_kinded: (await import('../testing/probes')).probeKinded,
  } as Record<string, DesignationType>,
}));

// jsdom has no canvas: uPlot is replaced by a stand-in that draws nothing.
vi.mock('uplot', () => {
  class FakePlot {
    static paths = { stepped: () => () => null };
    static tzDate = (d: Date) => d;
    /** How many plots have been made: each draw makes one, reading the colors as it does. */
    static made = 0;
    constructor() {
      FakePlot.made++;
    }
    setData(): void {}
    setSize(): void {}
    redraw(): void {}
    destroy(): void {}
  }
  return { default: FakePlot };
});

// Every history request waits until the test answers it, so the test decides the order in which
// responses arrive.
// What `GET /devices/{id}/remote-settings` answers; none unless a test sets them.
const remoteSettings = vi.hoisted(() => ({ list: [] as unknown[] }));
// What `GET /devices/{id}/automation` answers; none unless a test sets them.
const automation = vi.hoisted(() => ({ list: [] as unknown[] }));
const pending = vi.hoisted(
  () => [] as { path: string; resolve: (v: unknown) => void; reject: (e: Error) => void }[],
);
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) =>
    path.startsWith('/alert-events')
      ? Promise.resolve({ items: [] })
      : path.endsWith('/remote-settings')
        ? Promise.resolve(remoteSettings.list)
        : path.endsWith('/automation')
          ? Promise.resolve(automation.list)
          : new Promise((resolve, reject) => pending.push({ path, resolve, reject })),
  // No write answers: a test sees its control while the request is still running.
  send: () => new Promise(() => {}),
}));

class NoResize {
  observe(): void {}
  disconnect(): void {}
}

function prop(property: string, unit: string, derived = false, label?: string): Property {
  return {
    property,
    source: derived ? 'derived' : 'self-description',
    type: 'numeric',
    name: property,
    label,
    unit,
    access: 1,
    writable: false,
    diagnostic: false,
    derived,
  };
}

function device(id: string): Device {
  return {
    id,
    transport: 'probe',
    friendly_name: id,
    label: id,
    location: null,
    type: 'EndDevice',
    model: 'SNZB-02WD',
    vendor: 'SONOFF',
    description: null,
    power_source: 'Battery',
    battery_powered: true,
    in_catalog: true,
    availability: 'online',
    last_seen: null,
    properties: [
      prop('temperature', '°C'),
      prop('humidity', '%'),
      prop('dew_point', '°C', true, 'Dew point'),
      prop('absolute_humidity', 'g/m³', true, 'Absolute humidity'),
    ],
    state: {},
    stale_after: null,
    designation: null,
    card_properties: null,
    stored_label: null,
    firmware: null,
  };
}

const T0 = '2026-11-29T10:00:00Z';

/** Takes the oldest pending request for `property` off the queue. */
function take(property: string): (typeof pending)[number] {
  const i = pending.findIndex((r) => r.path.includes(`/properties/${property}/readings`));
  expect(i, `no pending request for ${property}`).toBeGreaterThanOrEqual(0);
  return pending.splice(i, 1)[0]!;
}

const settle = () => new Promise((done) => setTimeout(done));

/** Answers the oldest pending request for `property` with one raw reading of `value`. */
async function answer(property: string, value: number, unit: string): Promise<void> {
  const r = take(property);
  const s: Series = {
    device_id: 'a',
    property,
    unit,
    resolution: 'raw',
    from: '2026-11-28T00:00:00Z',
    to: '2026-11-30T00:00:00Z',
    items: [{ ts: T0, value }],
  };
  r.resolve(s);
  await settle();
}

/** Fails the oldest pending request for `property`. */
async function fail(property: string): Promise<void> {
  take(property).reject(new Error('network error'));
  await settle();
}

const measure = () => screen.getByRole('group', { name: 'Humidity measure' });
const pressed = (name: string) =>
  within(measure()).getByRole('button', { name }).getAttribute('aria-pressed');
const chart = (name: string) => screen.getByRole('figure', { name });

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResize);
  pending.length = 0;
  app.devices = { a: device('a'), b: device('b') };
  app.lastEvent = null;
  app.transportModules = { probe: probeTransport };
});

afterEach(() => {
  vi.unstubAllGlobals();
  app.me = null;
  app.site = null;
  remoteSettings.list = [];
  automation.list = [];
});

// docs/specs/derived-humidity.md, Device page (issue #83)
describe('humidity measure toggle', () => {
  test('opens on dew point and switches the shared chart to absolute humidity', async () => {
    render(DevicePage, { id: 'a' });
    expect(pressed('Dew point')).toBe('true');
    expect(pressed('Absolute humidity')).toBe('false');
    expect(chart('Dew point (calculated)')).toBeTruthy();

    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));

    expect(pressed('Dew point')).toBe('false');
    expect(pressed('Absolute humidity')).toBe('true');
    expect(chart('Absolute humidity (calculated)')).toBeTruthy();
    expect(screen.queryByRole('figure', { name: 'Dew point (calculated)' })).toBeNull();
    expect(pending.some((r) => r.path.includes('/properties/absolute_humidity/'))).toBe(true);

    await fireEvent.click(within(measure()).getByRole('button', { name: 'Dew point' }));

    expect(pressed('Dew point')).toBe('true');
    expect(pressed('Absolute humidity')).toBe('false');
    expect(chart('Dew point (calculated)')).toBeTruthy();
    expect(screen.queryByRole('figure', { name: 'Absolute humidity (calculated)' })).toBeNull();
  });

  test('goes back to dew point on another device', async () => {
    const { rerender } = render(DevicePage, { id: 'a' });
    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));
    expect(pressed('Absolute humidity')).toBe('true');

    await rerender({ id: 'b' });

    expect(pressed('Dew point')).toBe('true');
    expect(chart('Dew point (calculated)')).toBeTruthy();
  });
});

describe('the shared chart after a switch', () => {
  test('stops showing the previous measure while the next one loads', async () => {
    render(DevicePage, { id: 'a' });
    await answer('dew_point', 9.3, '°C');
    expect(chart('Dew point (calculated)').textContent).toContain('latest 9.3');

    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));

    expect(chart('Absolute humidity (calculated)').textContent).not.toContain('latest');
  });

  test('draws nothing from a slow response for the measure switched away from', async () => {
    render(DevicePage, { id: 'a' });
    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));

    await answer('absolute_humidity', 8.62, 'g/m³');
    await answer('dew_point', 9.3, '°C');

    const text = chart('Absolute humidity (calculated)').textContent;
    expect(text).toContain('latest 8.62');
    expect(text).not.toContain('9.3');
  });

  test('shows no error from a failed request for the measure switched away from', async () => {
    render(DevicePage, { id: 'a' });
    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));

    await answer('absolute_humidity', 8.62, 'g/m³');
    await fail('dew_point');

    const text = chart('Absolute humidity (calculated)').textContent;
    expect(text).toContain('latest 8.62');
    expect(text).not.toContain('Could not load history');
  });

  test('appends a live reading from this device of the measure it shows only', async () => {
    render(DevicePage, { id: 'a' });
    await fireEvent.click(within(measure()).getByRole('button', { name: 'Absolute humidity' }));
    await answer('absolute_humidity', 8.62, 'g/m³');
    expect(chart('Absolute humidity (calculated)').textContent).toContain('1 readings');

    app.lastEvent = {
      device: 'b',
      ts: '2026-11-29T10:01:00Z',
      state: { temperature: 21, humidity: 55, dew_point: 11.6, absolute_humidity: 9.41 },
    };
    app.tick++;
    await settle();
    expect(chart('Absolute humidity (calculated)').textContent).toContain('1 readings');

    app.lastEvent = {
      device: 'a',
      ts: '2026-11-29T10:01:00Z',
      state: { temperature: 21, humidity: 55, dew_point: 11.6, absolute_humidity: 9.41 },
    };
    app.tick++;
    await settle();

    const text = chart('Absolute humidity (calculated)').textContent;
    expect(text).toContain('2 readings');
    expect(text).toContain('latest 9.41');
  });
});

// Issue #93: the settings follow a reload of the same device, and start over on another.
describe('device settings', () => {
  test('an unsaved edit stays with the device it was made on', async () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = {
      device_settings_source: 'database',
      features: { control: false, pairing: false, push: false },
      transports: [transportEntry()],
    } as unknown as Site;
    const { rerender } = render(DevicePage, { id: 'a' });
    const stale = () => screen.getByLabelText('Stale after') as HTMLInputElement;
    await fireEvent.input(stale(), { target: { value: '6h' } });

    await rerender({ id: 'b' });

    expect(stale().value).toBe('');
  });
});

describe('color scheme', () => {
  // issue #97: a chart reads its colors when it draws, so a color scheme change redraws it.
  test('redraws a drawn chart when the color scheme changes', async () => {
    const plots = (await import('uplot')).default as unknown as { made: number };
    render(DevicePage, { id: 'a' });
    await answer('temperature', 20, '°C');
    const before = plots.made;
    expect(before).toBeGreaterThan(0);
    app.scheme++;
    await settle();
    expect(plots.made).toBeGreaterThan(before);
  });
});

// docs/specs/transports.md: the owning transport's slot and the core controls its flags allow.
describe("the owning transport's part", () => {
  const site = (pairing: boolean, transports = [transportEntry()]) =>
    ({
      device_settings_source: 'config',
      locations_source: 'config',
      features: { control: false, pairing, push: false },
      transports,
    }) as unknown as Site;
  const admin = () => screen.queryByRole('button', { name: 'Probe a' });
  const button = (name: string) => screen.queryByRole('button', { name });
  const info = () =>
    screen.getByRole('region', { name: 'Device' }).textContent!.replace(/\s+/g, ' ');

  // docs/specs/z2m-maintenance.md, The controls: after Rename and before Device settings.
  test("puts the transport's controls after Rename and before Device settings", () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = { ...site(true), device_settings_source: 'database' } as unknown as Site;
    render(DevicePage, { id: 'a' });
    const follows = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(button('Rename')!.compareDocumentPosition(admin()!) & follows).toBeTruthy();
    expect(
      admin()!.compareDocumentPosition(screen.getByLabelText('Stale after')) & follows,
    ).toBeTruthy();
    expect(screen.getByText('Probe outcome')).toBeTruthy();
  });

  test.each([true, false])("shows an admin the transport's controls with pairing %s", (pairing) => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(pairing);
    render(DevicePage, { id: 'a' });
    expect(admin()).toBeTruthy();
  });

  test.each(['operator', 'viewer'])(
    "shows an %s no transport's controls, rename or raw messages",
    (role) => {
      app.me = testMe([role], { units: 'celsius' });
      app.site = site(true);
      render(DevicePage, { id: 'a' });
      expect(admin()).toBeNull();
      expect(button('Rename')).toBeNull();
      expect(button('Show raw messages')).toBeNull();
      expect(button('Remove device')).toBeNull();
    },
  );

  test('names the transport for a device it no longer lists, and shows none of its controls', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true);
    app.devices = { a: { ...device('a'), in_catalog: false } };
    render(DevicePage, { id: 'a' });
    expect(screen.getByText("not in Probe's device list")).toBeTruthy();
    expect(admin()).toBeNull();
    expect(button('Rename')).toBeNull();
    expect(button('Remove device')).toBeNull();
  });

  // criterion 12: no maintenance, raw-message view, rename or remove.
  test('shows nothing of a transport that is not enabled, and says so', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true, []);
    render(DevicePage, { id: 'a' });
    expect(admin()).toBeNull();
    expect(button('Rename')).toBeNull();
    expect(button('Show raw messages')).toBeNull();
    expect(button('Remove device')).toBeNull();
    expect(screen.getByText('probe is not enabled')).toBeTruthy();
    expect(info()).toContain('Transport probe, not enabled');
  });

  test.each([
    ['maintenance', () => admin()],
    ['rename', () => button('Rename')],
    ['raw_messages', () => button('Show raw messages')],
    ['remove', () => button('Remove device')],
  ] as const)('shows what %s allows only while the transport has it', (flag, shown) => {
    app.me = testMe(['admin'], { units: 'celsius' });
    const all = transportEntry().capabilities;
    app.site = site(true, [transportEntry({ capabilities: all.filter((c) => c !== flag) })]);
    const { unmount } = render(DevicePage, { id: 'a' });
    expect(shown()).toBeNull();
    unmount();
    app.site = site(true);
    render(DevicePage, { id: 'a' });
    expect(shown()).toBeTruthy();
  });

  // criterion 27.
  test.each([
    [true, 'Transport Probe Experimental'],
    [false, 'Transport Probe Type'],
  ])('labels an experimental (%s) transport', (experimental, text) => {
    app.me = testMe(['viewer'], { units: 'celsius' });
    app.site = site(false, [transportEntry({ experimental })]);
    render(DevicePage, { id: 'a' });
    expect(info()).toContain(text);
  });

  test('asks before a remove, naming the transport', async () => {
    const asked: string[] = [];
    vi.stubGlobal('confirm', (q: string) => {
      asked.push(q);
      return false;
    });
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true);
    render(DevicePage, { id: 'a' });
    await fireEvent.click(button('Remove device')!);
    expect(asked).toEqual([
      'Remove a from Probe? To use it again, you will have to pair it again.',
    ]);
  });
});

// Issue #88: the route keeps only the last `limit` hourly points, 5,000 unless asked, and refuses
// a limit over 20,000.
describe('history request', () => {
  test('asks for every hourly point of the 1-year window', async () => {
    app.me = testMe(['viewer']);
    render(DevicePage, { id: 'a' });
    const ranges = screen.getByRole('group', { name: 'Time range' });
    await fireEvent.click(within(ranges).getByRole('button', { name: '1 year' }));

    const r = pending.filter((q) => q.path.includes('/properties/temperature/readings')).at(-1)!;
    const q = new URL(r.path, 'http://sensable.test').searchParams;
    const hours = (Date.parse(q.get('to')!) - Date.parse(q.get('from')!)) / 3600_000;
    expect(hours).toBe(24 * 365);
    expect(Number(q.get('limit'))).toBeGreaterThan(hours);
    expect(Number(q.get('limit'))).toBeLessThanOrEqual(20000);
  });
});

// docs/specs/kind-add-ons.md, Web designation type: the row is the type's term and text.
describe('designation', () => {
  test("shows the type's term and its description of the designation", () => {
    const d = device('a');
    const probed: ProbeDesignation = { kind: 'probe_type', name: 'Heater', source: 'power' };
    d.designation = probed;
    app.devices = { a: d };
    render(DevicePage, { id: 'a' });
    const info = screen.getByRole('region', { name: 'Device' });
    expect(info.textContent?.replace(/\s+/g, ' ')).toContain('Probed Heater probes power');
  });

  // docs/specs/designation-kinds.md, Behavior 13.
  test("a kinded designation's row is headed by its kind's name, or its id once removed", () => {
    const d = device('a');
    const lamp: ProbeKindedDesignation = {
      kind: 'probe_kinded',
      device_kind: 'light',
      name: 'Porch light',
      source: 'state',
    };
    d.designation = lamp;
    app.devices = { a: d };
    app.kinds = [{ id: 'light', name: 'Light', used_by: 1 }];
    render(DevicePage, { id: 'a' });
    const info = () => screen.getByRole('region', { name: 'Device' }).textContent ?? '';
    expect(info().replace(/\s+/g, ' ')).toContain('Light Porch light kinded-probes state');
    app.kinds = [];
    return tick().then(() =>
      expect(info().replace(/\s+/g, ' ')).toContain('light Porch light kinded-probes state'),
    );
  });

  test('shows nothing for a device without one', () => {
    render(DevicePage, { id: 'a' });
    expect(screen.getByRole('region', { name: 'Device' }).textContent).not.toContain('Probed');
  });
});

// docs/specs/user-prefs.md, rule 6
describe('the history range', () => {
  test("starts at the user's saved range", () => {
    app.me = testMe(['viewer'], { display: { range_hours: 168 } });
    render(DevicePage, { id: 'a' });
    const range = screen.getByRole('group', { name: 'Time range' });
    const on = within(range)
      .getAllByRole('button')
      .filter((b) => b.getAttribute('aria-pressed') === 'true');
    expect(on.map((b) => b.getAttribute('aria-label'))).toEqual(['7 days']);
    expect(pending.every((r) => r.path.includes('/readings'))).toBe(true);
    const from = new URLSearchParams(pending[0]!.path.split('?')[1]).get('from')!;
    const to = new URLSearchParams(pending[0]!.path.split('?')[1]).get('to')!;
    expect((Date.parse(to) - Date.parse(from)) / 3600_000).toBe(168);
  });
});

// docs/specs/alerts-per-device.md, Behavior 10: admins only, for a device its transport lists, once
// alerts are managed in Sensable; after the Settings section.
describe('the Alerts section', () => {
  const site = (alerts: 'config' | 'database', settings: 'config' | 'database' = 'database') =>
    ({
      device_settings_source: settings,
      locations_source: 'config',
      alerts_source: alerts,
      features: { control: false, pairing: false, push: false },
      transports: [transportEntry()],
    }) as unknown as Site;
  const heading = () => screen.queryByRole('heading', { name: 'Alerts', level: 3 });

  test('is shown to an admin after the Settings section', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site('database');
    render(DevicePage, { id: 'a' });
    const settings = screen.getByRole('heading', { name: 'Settings', level: 3 });
    expect(
      settings.compareDocumentPosition(heading()!) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
  });

  test('is shown without the Settings section while device settings are in the file', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site('database', 'config');
    render(DevicePage, { id: 'a' });
    expect(heading()).toBeTruthy();
  });

  test.each(['operator', 'viewer'])('is not shown to an %s', (role) => {
    app.me = testMe([role], { units: 'celsius' });
    app.site = site('database');
    render(DevicePage, { id: 'a' });
    expect(heading()).toBeNull();
  });

  test('is not shown before alerts are managed in Sensable', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site('config');
    render(DevicePage, { id: 'a' });
    expect(heading()).toBeNull();
  });

  test('is not shown for a device its transport no longer lists', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site('database');
    app.devices = { a: { ...device('a'), in_catalog: false } };
    render(DevicePage, { id: 'a' });
    expect(heading()).toBeNull();
  });
});

// docs/specs/derived-humidity.md, Calculated marker
describe('the calculated marker', () => {
  test('follows a derived label in its chart heading and Current values term only', async () => {
    const d = device('a');
    d.state = { temperature: 20, humidity: 50, dew_point: 9.26, absolute_humidity: 8.62 };
    app.devices = { a: d };
    render(DevicePage, { id: 'a' });
    await settle();

    const heading = within(chart('Dew point (calculated)')).getByRole('heading');
    expect(heading.querySelector('.calculated')?.textContent).toBe('(calculated)');
    expect(within(chart('Temperature')).getByRole('heading').textContent).toBe('Temperature');
    expect(within(measure()).getByRole('button', { name: 'Dew point' })).toBeTruthy();

    const now = screen.getByRole('region', { name: 'Current values' });
    const terms = [...now.querySelectorAll('dt')].map((t) => t.textContent);
    expect(terms).toEqual([
      'Temperature',
      'Humidity',
      'Dew point (calculated)',
      'Absolute humidity (calculated)',
    ]);
    expect(now.querySelectorAll('dt .calculated')).toHaveLength(2);
  });
});

// docs/specs/remote-settings.md, Behavior 8: a setting Sensable can change leaves Current values for
// a section of its own; a config property it cannot change stays.
test('listed settings move out of Current values', async () => {
  const d = device('a');
  const config = { access: 7, writable: true, category: 'config' };
  d.properties = [
    ...d.properties,
    { ...prop('temperature_units', ''), ...config, type: 'enum' },
    { ...prop('firmware_mode', ''), ...config, access: 1, writable: false, type: 'enum' },
  ];
  d.state = { temperature_units: 'celsius', firmware_mode: 'normal' };
  app.devices = { a: d };
  remoteSettings.list = [
    {
      key: 'temperature_units',
      label: 'Temperature units',
      type: 'choice',
      min: null,
      max: null,
      step: null,
      unit: null,
      choices: ['celsius', 'fahrenheit'],
      description: null,
      value: 'celsius',
      request: null,
    },
  ];
  render(DevicePage, { id: 'a' });
  await settle();
  const now = screen.getByRole('region', { name: 'Current values' });
  expect(now.textContent).toContain('Firmware mode');
  expect(now.textContent).not.toContain('Temperature units');
  const remote = screen.getByRole('region', { name: 'Settings on the device' });
  expect(remote.textContent).toContain('Temperature units');
});

// docs/specs/automations.md, Behavior 19, and scheduled-events.md, Behavior 12: beside a control
// that rules or events set, the page says so, and how long a change here lasts.
const RULED = 'Automation rules control this; a change here lasts only while no rule holds.';
const TIMED = 'Scheduled events control this; a change here lasts until the next event.';
const BOTH =
  'Automation rules and events control this; a change here lasts until a rule holds or the next event.';
test.each([
  ['rules', true, false, RULED],
  ['events', false, true, TIMED],
  ['rules and events', true, true, BOTH],
  ['no output', false, false, null],
])('a control with %s carries its note', async (_, withRules, withEvents, note) => {
  const ruled = withRules || withEvents;
  const d = device('a');
  d.properties = [
    ...d.properties,
    {
      ...prop('state', ''),
      type: 'binary',
      access: 7,
      writable: true,
      value_on: 'ON',
      value_off: 'OFF',
    },
  ];
  d.state = { state: 'OFF' };
  app.devices = { a: d };
  app.me = testMe(['operator'], { units: 'celsius' });
  app.site = {
    timezone: 'UTC',
    features: { control: true, pairing: false, push: false },
    transports: [transportEntry()],
  } as unknown as Site;
  automation.list = ruled
    ? [
        {
          property: 'state',
          winner: 'off',
          fallback: 'off',
          pause_for: 3600,
          paused_until: null,
          rules: withRules
            ? [{ id: 1, sensor: 'a', property: 'state', op: 'above', value: 1, hold: 0, set: 'on' }]
            : [],
          events: withEvents
            ? [
                {
                  id: 1,
                  set: 'on',
                  at: 'time',
                  time: '19:00',
                  offset: 0,
                  days: ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'],
                },
              ]
            : [],
          scheduled: null,
          next: null,
          status: {
            reason: 'idle',
            value: null,
            rule: null,
            sensor: null,
            since: null,
            trying_since: null,
            tries: 0,
          },
        },
      ]
    : [];
  render(DevicePage, { id: 'a' });
  await settle();
  const control = screen.getByRole('region', { name: 'Control' });
  const notes = [RULED, TIMED, BOTH].filter((n) => within(control).queryByText(n));
  expect(notes).toEqual(note ? [note] : []);
});

describe('a device whose ID holds a colon', () => {
  test('shows its page and asks for its readings at the encoded ID', async () => {
    // docs/specs/transports.md, criterion 9.
    const id = 'zigbee:0xa4c1380000000001';
    app.devices = { [id]: { ...device('a'), id } };
    render(DevicePage, { id });
    expect(screen.getByRole('heading', { level: 1 }).textContent).toContain(app.devices[id]!.label);
    await tick();
    const reads = pending.filter((r) => r.path.includes('/readings'));
    expect(reads.length).toBeGreaterThan(0);
    for (const r of reads)
      expect(r.path.startsWith(`/devices/${encodeURIComponent(id)}/`)).toBe(true);
  });
});

// docs/specs/firmware-updates.md, Behaviors 20 and 22.
describe('firmware', () => {
  const site = (capabilities?: string[]) =>
    ({
      device_settings_source: 'config',
      locations_source: 'config',
      features: { control: false, pairing: false, push: false, firmware: true },
      transports: [transportEntry(capabilities ? { capabilities: capabilities as never } : {})],
    }) as unknown as Site;
  const available = {
    state: 'available',
    installed: '4101',
    available: '4103',
    progress: null,
    remaining: null,
    notes: null,
    source: null,
  } as const;

  test('the header carries the status pill beside the Online pill', () => {
    app.me = testMe(['viewer'], { units: 'celsius' });
    app.site = site();
    app.devices = { a: { ...device('a'), firmware: available } };
    render(DevicePage, { id: 'a' });
    const header = screen.getByRole('heading', { level: 1 }).parentElement!;
    const pills = [...header.querySelectorAll('.badge')].map((b) => b.textContent?.trim());
    expect(pills).toEqual(['Online', 'Update available']);
  });

  test('the header pill links to the Firmware section', () => {
    app.me = testMe(['viewer'], { units: 'celsius' });
    app.site = site();
    app.devices = { a: { ...device('a'), firmware: available } };
    render(DevicePage, { id: 'a' });
    const link = screen.getByRole('link', { name: 'Update available' });
    expect(link.getAttribute('href')).toBe('#fw');
    expect(document.getElementById('fw')?.textContent).toBe('Firmware');
  });

  test('with no Firmware section the header pill is not a link', () => {
    app.me = testMe(['viewer'], { units: 'celsius' });
    app.site = site(['commands']);
    app.devices = { a: { ...device('a'), firmware: available } };
    render(DevicePage, { id: 'a' });
    expect(screen.getByText('Update available')).toBeTruthy();
    expect(screen.queryByRole('link', { name: 'Update available' })).toBeNull();
  });

  test('the page holds a Firmware section for a transport with firmware only', () => {
    app.me = testMe(['viewer'], { units: 'celsius' });
    app.site = site();
    app.devices = { a: { ...device('a'), firmware: available } };
    const { unmount } = render(DevicePage, { id: 'a' });
    expect(screen.getByRole('heading', { name: 'Firmware' })).toBeTruthy();
    unmount();
    app.site = site(['commands']);
    render(DevicePage, { id: 'a' });
    expect(screen.queryByRole('heading', { name: 'Firmware' })).toBeNull();
  });
});
