// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { cleanup, render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import type { Automation } from '../lib/automations';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Panel, Property, Site } from '../lib/types';
import LocationPage from './Location.svelte';

const api = vi.hoisted(() => ({
  answers: {} as Record<string, unknown[]>,
  failing: new Set<string>(),
  gets: [] as string[],
  held: [] as Promise<void>[],
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: async (path: string) => {
    api.gets.push(path);
    const answer = api.answers[path] ?? [];
    await api.held.shift();
    if (api.failing.has(path)) throw new Error('down');
    return answer;
  },
}));

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));

const panel = (id: string, title: string, extra: Partial<Panel> = {}): Panel => ({
  kind: 'probe',
  id,
  location_id: 'greenhouse',
  title,
  available: true,
  placed: true,
  installed: true,
  settings: { value: 'x' },
  ...extra,
});

const section = (name: string) => screen.getByRole('region', { name });

beforeEach(() => {
  app.site = {
    locations: [{ id: 'greenhouse', name: 'Greenhouse', parent: null }],
    device_settings_source: 'config',
  } as unknown as Site;
  app.me = null;
  app.devices = {};
  app.panels = [];
  app.automationChanges = {};
  api.answers = {};
  api.failing = new Set();
  api.gets = [];
  api.held = [];
});

describe('panels on a location', () => {
  test("draws an available panel with its kind's component", () => {
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain('Probe drawing over 24 hours');
  });

  // docs/specs/user-prefs.md, rule 6
  test("starts at the user's saved range", () => {
    app.me = testMe(['viewer'], { display: { range_hours: 720 } });
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain('Probe drawing over 720 hours');
  });

  test("says when none of a panel's devices are available", () => {
    app.panels = [panel('p1', 'Probe one', { available: false, settings: null })];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain(
      "None of this panel's devices are available.",
    );
  });

  test('shows no panel editor, even to an admin managing device settings in Sensable', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = testMe(['admin']);
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('region', { name: 'Edit panels' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add panel' })).toBeNull();
  });

  test('links an admin managing device settings in Sensable to its panels on Administration', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = testMe(['admin']);
    render(LocationPage, { id: 'greenhouse' });
    const link = screen.getByRole('link', { name: 'Edit panels' });
    expect(link.getAttribute('href')).toBe('/admin?location=greenhouse');
  });

  test('gives the link to no admin while device settings are in the config', () => {
    app.me = testMe(['admin']);
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('link', { name: 'Edit panels' })).toBeNull();
  });

  test('gives the link to no operator', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = testMe(['operator']);
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('link', { name: 'Edit panels' })).toBeNull();
  });

  test("says when a panel's kind is not installed", () => {
    const gone = { kind: 'gone', installed: false, available: false, settings: null };
    app.panels = [panel('g1', 'Gone one', gone)];
    render(LocationPage, { id: 'greenhouse' });
    const text = section('Gone one').textContent!.replace(/\s+/g, ' ');
    expect(text).toContain("This panel's kind, gone, is not installed.");
    expect(section('Gone one').querySelector('code')?.textContent).toBe('gone');
  });
});

// docs/specs/automations-by-location.md
describe('rules on a location', () => {
  const settle = () => new Promise((done) => setTimeout(done));
  const path = (id: string) => `/devices/${id}/automation`;

  function switchable(property: string, name = property): Property {
    return {
      property,
      name,
      type: 'binary',
      access: 7,
      writable: true,
      value_on: 'ON',
      value_off: 'OFF',
    } as Property;
  }
  const reading = {
    property: 'temperature',
    name: 'temperature',
    type: 'numeric',
    unit: '°C',
    access: 1,
  } as Property;

  function dev(id: string, label: string, properties: Property[], at = 'greenhouse'): Device {
    return {
      id,
      friendly_name: id,
      label,
      properties,
      state: {},
      card_properties: [],
      in_catalog: true,
      location: { id: at, name: at },
    } as unknown as Device;
  }

  function automation(property: string, value = 12.8): Automation {
    return {
      property,
      winner: 'off',
      fallback: 'on',
      pause_for: 3600,
      paused_until: null,
      rules: [
        { id: 1, sensor: 'lower', property: 'temperature', op: 'below', value, hold: 0, set: 'on' },
      ],
      events: [],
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
    };
  }

  const LOWER = dev('lower', 'Thermometer Lower', [reading]);
  const HEATER = dev('heater', 'Heater', [switchable('state')]);
  const STRIP = dev('strip', 'Strip', [switchable('state_l2', 'L2'), switchable('state_l1', 'L1')]);
  const FAN = dev('fan', 'Fan', [switchable('state')]);

  async function page(): Promise<void> {
    render(LocationPage, { id: 'greenhouse' });
    await settle();
  }
  const rules = () => screen.getByRole('region', { name: 'Automation rules' });
  const WEEK = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;

  beforeEach(() => {
    app.me = testMe(['viewer'], { units: 'fahrenheit' });
    app.site = {
      ...app.site!,
      features: { control: true },
      timezone: 'UTC',
      units: { temperature: 'celsius' },
    } as unknown as Site;
  });

  test('sits between the panels and the devices, with a link and summary per output', async () => {
    app.panels = [panel('p1', 'Probe one')];
    app.devices = { lower: LOWER, heater: HEATER };
    api.answers[path('heater')] = [automation('state')];
    await page();
    const order = screen.getAllByRole('region').map((r) => r.getAttribute('aria-labelledby'));
    const names = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent);
    expect(names.indexOf('Automation rules')).toBeGreaterThan(names.indexOf('Probe one'));
    expect(names.indexOf('Automation rules')).toBeLessThan(names.indexOf('Devices'));
    expect(order.length).toBe(3);
    const link = within(rules()).getByRole('link', { name: 'Heater' });
    expect(link.getAttribute('href')).toBe('/devices/heater');
    expect(within(rules()).getByRole('status').textContent).toBe('No rule holds');
    expect(within(rules()).getByRole('listitem').textContent).toBe(
      'On when Thermometer Lower below 55 °F',
    );
    expect(rules().textContent).not.toContain('State');
  });

  test('lists outputs by device label, then property label, naming a property only when several could be outputs', async () => {
    app.devices = { strip: STRIP, heater: HEATER, lower: LOWER };
    api.answers[path('heater')] = [automation('state')];
    api.answers[path('strip')] = [automation('state_l1'), automation('state_l2')];
    await page();
    const heads = within(rules())
      .getAllByRole('heading', { level: 3 })
      .map((h) => h.textContent?.replace(/\s+/g, ' ').trim());
    expect(heads).toEqual(['Heater', 'Strip: L1', 'Strip: L2']);
  });

  test('shows no section where no device has rules', async () => {
    app.devices = { lower: LOWER, heater: HEATER };
    await page();
    expect(screen.queryByRole('region', { name: 'Automation rules' })).toBeNull();
  });

  test('leaves out a device in a location inside this one, and does not read it', async () => {
    app.site = {
      ...app.site!,
      locations: [...app.site!.locations, { id: 'bench', name: 'Bench', parent: 'greenhouse' }],
    } as Site;
    app.devices = { heater: HEATER, fan: dev('fan', 'Fan', [switchable('state')], 'bench') };
    api.answers[path('fan')] = [automation('state')];
    await page();
    expect(screen.queryByRole('region', { name: 'Automation rules' })).toBeNull();
    expect(api.gets).toEqual([path('heater')]);
  });

  test('reads only the devices that could be outputs, each once', async () => {
    app.devices = { lower: LOWER, heater: HEATER, fan: FAN };
    await page();
    expect(api.gets.sort()).toEqual([path('fan'), path('heater')]);
  });

  test('offers no Resume and no form to any role, even while paused', async () => {
    app.devices = { heater: HEATER, lower: LOWER };
    api.answers[path('heater')] = [
      {
        ...automation('state'),
        paused_until: '2026-12-06T17:30:00Z',
        status: { reason: 'paused', value: null, rule: null, sensor: null, since: null },
      },
    ];
    for (const role of ['viewer', 'operator', 'admin'] as const) {
      app.me = testMe([role]);
      await page();
      expect(within(rules()).getByRole('status').textContent).toMatch(/^Paused until/);
      expect(within(rules()).queryAllByRole('button')).toEqual([]);
      expect(rules().querySelector('form')).toBeNull();
      cleanup();
    }
  });

  test('reads a device again on its automation event, and on a reconnect', async () => {
    app.devices = { heater: HEATER, fan: FAN, lower: LOWER };
    await page();
    api.gets = [];
    app.automationChanges.heater = 1;
    await settle();
    expect(api.gets).toEqual([path('heater')]);
    api.gets = [];
    app.automationChanges.other = 1;
    await settle();
    expect(api.gets).toEqual([]);
    app.resyncs++;
    await settle();
    expect(api.gets.sort()).toEqual([path('fan'), path('heater')]);
  });

  test('an older answer arriving after a newer one does not replace it', async () => {
    app.devices = { heater: HEATER, lower: LOWER };
    api.answers[path('heater')] = [automation('state', 12.8)];
    let release!: () => void;
    api.held = [new Promise<void>((done) => (release = done))];
    render(LocationPage, { id: 'greenhouse' });
    await settle();
    api.answers[path('heater')] = [automation('state', 15)];
    app.automationChanges.heater = 1;
    await settle();
    release();
    await settle();
    expect(within(rules()).getByRole('listitem').textContent).toBe(
      'On when Thermometer Lower below 59 °F',
    );
  });

  test('a failed read leaves that device out and the rest shown', async () => {
    app.devices = { heater: HEATER, fan: FAN, lower: LOWER };
    api.answers[path('heater')] = [automation('state')];
    api.answers[path('fan')] = [automation('state')];
    await page();
    expect(within(rules()).getByRole('link', { name: 'Fan' })).toBeTruthy();
    api.failing.add(path('fan'));
    app.automationChanges = { ...app.automationChanges, fan: 1 };
    await settle();
    expect(within(rules()).getByRole('link', { name: 'Heater' })).toBeTruthy();
    expect(within(rules()).queryByRole('link', { name: 'Fan' })).toBeNull();
  });

  // docs/specs/scheduled-events.md, Behavior 17 and acceptance criterion 13.
  test('shows an output with only events, with its sentences and without the winner line', async () => {
    vi.useFakeTimers({ toFake: ['Date'] });
    vi.setSystemTime(new Date('2026-12-14T12:00:00Z'));
    try {
      app.site = { ...app.site!, has_location: true } as Site;
      app.me = testMe(['viewer'], { display: { clock: '12h' } });
      app.devices = { lower: LOWER, heater: HEATER };
      api.answers[path('heater')] = [
        {
          ...automation('state'),
          rules: [],
          events: [
            { id: 1, set: 'on', at: 'time', time: '19:00', offset: 0, days: [...WEEK] },
            { id: 2, set: 'off', at: 'sunset', time: null, offset: 15, days: [...WEEK] },
          ],
          next: { value: 'on', at: '2026-12-14T19:00:00Z' },
        },
      ];
      await page();
      const section = rules();
      expect(within(section).getByRole('link', { name: 'Heater' })).toBeTruthy();
      expect(within(section).getByRole('status').textContent).toBe('Waiting for the next event');
      expect(
        within(section)
          .getAllByRole('listitem')
          .map((li) => li.textContent),
      ).toEqual(['On at 7:00 PM', 'Off 15 min after sunset']);
      expect(within(section).getByText(/^Next: on at 7:00\sPM$/)).toBeTruthy();
      expect(section.textContent).not.toContain('When rules disagree');
    } finally {
      vi.useRealTimers();
    }
  });
});
