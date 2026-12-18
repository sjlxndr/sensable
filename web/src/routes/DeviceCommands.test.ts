// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The device page's command status line (docs/specs/command-tracking.md, Behavior 16 to 19).
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import type { Intent } from '../lib/commands';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import { transportEntry } from '../testing/transports';
import type { Device, Property, Site } from '../lib/types';
import DevicePage from './Device.svelte';

vi.mock('uplot', () => {
  class FakePlot {
    static paths = { stepped: () => () => null };
    static tzDate = (d: Date) => d;
    setData(): void {}
    setSize(): void {}
    redraw(): void {}
    destroy(): void {}
  }
  return { default: FakePlot };
});

// What `GET /commands` answers, and how many times the page asked.
const server = vi.hoisted(() => ({
  commands: [] as unknown[],
  reads: 0,
  posted: 0,
  // Each read is answered once this settles, with the list as it was when the read was sent.
  held: Promise.resolve(),
  answer: { status: 'pending', intent: null } as unknown,
  // While set, the POST is refused with it.
  refusal: null as Error | null,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) => {
    if (path === '/commands') {
      server.reads++;
      const list = server.commands;
      return server.held.then(() => list);
    }
    if (path.startsWith('/alert-events')) return Promise.resolve({ items: [] });
    return new Promise(() => {});
  },
  send: () => {
    server.posted++;
    return server.refusal ? Promise.reject(server.refusal) : Promise.resolve(server.answer);
  },
}));

class NoResize {
  observe(): void {}
  disconnect(): void {}
}

const NOW = Date.parse('2026-12-03T10:00:00Z');
const iso = (ms: number) => new Date(ms).toISOString();

function plug(): Device {
  return {
    id: 'plug',
    transport: 'probe',
    friendly_name: 'plug',
    label: 'Plug',
    location: null,
    type: 'Router',
    model: '3RSP02028BZ',
    vendor: 'Third Reality',
    description: null,
    power_source: 'Mains (single phase)',
    battery_powered: false,
    in_catalog: true,
    availability: 'online',
    last_seen: null,
    properties: [
      {
        property: 'state',
        source: 'self-description',
        type: 'binary',
        name: 'state',
        label: 'State',
        access: 7,
        writable: true,
        diagnostic: false,
        derived: false,
        value_on: 'ON',
        value_off: 'OFF',
      },
    ],
    state: { state: 'ON' },
    stale_after: null,
    designation: null,
    card_properties: null,
    stored_label: null,
    firmware: null,
  } as Device;
}

function intent(over: Partial<Intent> = {}): Intent {
  return {
    id: 'c1',
    device: 'plug',
    property: 'state',
    value: 'OFF',
    status: 'pending',
    sends: 2,
    max_sends: 3,
    created: iso(NOW),
    deadline: iso(NOW + 15_000),
    ended: null,
    ...over,
  };
}

/** The first control's status line; the section's own line for a refused command follows. */
const status = () =>
  within(screen.getByRole('region', { name: 'Control' })).getAllByRole('status')[0]!;
const settle = () => vi.advanceTimersByTimeAsync(0);

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
  vi.setSystemTime(NOW);
  vi.stubGlobal('ResizeObserver', NoResize);
  server.commands = [];
  server.reads = 0;
  server.posted = 0;
  server.held = Promise.resolve();
  server.answer = { status: 'pending', intent: null };
  server.refusal = null;
  app.devices = { plug: plug() };
  app.commands = {};
  app.me = testMe(['operator'], { units: 'celsius' });
  app.site = {
    device_settings_source: 'database',
    features: { control: true, pairing: false, push: false },
    transports: [transportEntry()],
  } as unknown as Site;
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  app.me = null;
  app.site = null;
  app.commands = {};
});

describe('the status line', () => {
  test('shows the pending line with sends and max_sends', () => {
    app.commands = { c1: intent() };
    render(DevicePage, { id: 'plug' });
    expect(status().textContent).toBe('Turning off, waiting for the device (send 2 of 3).');
  });

  test('shows "of 5" for an intent whose max_sends is 5', () => {
    app.commands = { c1: intent({ sends: 1, max_sends: 5 }) };
    render(DevicePage, { id: 'plug' });
    expect(status().textContent).toBe('Turning off, waiting for the device (send 1 of 5).');
  });

  test('shows applied and not confirmed', async () => {
    app.commands = { c1: intent({ status: 'applied', deadline: null, ended: iso(NOW) }) };
    render(DevicePage, { id: 'plug' });
    expect(status().textContent).toBe('Applied.');
    app.commands = { c1: intent({ status: 'not_confirmed', deadline: null, ended: iso(NOW) }) };
    await settle();
    expect(status().textContent).toMatch(/^Not confirmed: the device did not report/);
  });

  test('shows the newer intent when one is replaced', () => {
    app.commands = {
      c1: intent({ status: 'replaced', deadline: null, ended: iso(NOW + 1) }),
      c2: intent({ id: 'c2', value: 'ON', sends: 1, created: iso(NOW + 1) }),
    };
    render(DevicePage, { id: 'plug' });
    expect(status().textContent).toBe('Turning on, waiting for the device (send 1 of 3).');
  });

  test('no longer says "Command sent" after a command', async () => {
    vi.stubGlobal('confirm', () => true);
    render(DevicePage, { id: 'plug' });
    await fireEvent.click(screen.getByRole('button', { name: /State: On/ }));
    await settle();
    expect(server.posted).toBe(1);
    expect(screen.queryByText(/Command sent/)).toBeNull();
  });

  // WCAG 2.2, 4.1.3: a live region is announced when its text changes after it is in the page,
  // so the line for a refused command is there, empty, before a refusal fills it.
  test('a refusal fills a status line that was already in the page', async () => {
    vi.stubGlobal('confirm', () => true);
    server.refusal = new ApiError(409, 'Device control is off.');
    render(DevicePage, { id: 'plug' });
    const control = within(screen.getByRole('region', { name: 'Control' }));
    const lines = control.queryAllByRole('status');
    await fireEvent.click(screen.getByRole('button', { name: /State: On/ }));
    await settle();
    expect(lines).toContain(control.getByText('Device control is off.'));
  });
});

describe('the deadline read', () => {
  test('reads once 5 s after the deadline, then shows "No word" if still pending', async () => {
    const it = intent();
    app.commands = { c1: it };
    server.commands = [it];
    render(DevicePage, { id: 'plug' });
    await vi.advanceTimersByTimeAsync(15_000 + 5_000 - 1);
    expect(server.reads).toBe(0);
    await vi.advanceTimersByTimeAsync(1);
    await settle();
    expect(server.reads).toBe(1);
    expect(status().textContent).toBe(
      'No word from Sensable on this command; reload the page to check.',
    );
    await vi.advanceTimersByTimeAsync(60_000);
    expect(server.reads).toBe(1);
  });

  test('a stale copy from a later read still shows "No word", with no further read', async () => {
    const it = intent();
    app.commands = { c1: it };
    server.commands = [it];
    render(DevicePage, { id: 'plug' });
    await vi.advanceTimersByTimeAsync(20_000);
    await app.loadCommands();
    await settle();
    expect(status().textContent).toMatch(/^No word from Sensable/);
    expect(server.reads).toBe(2);
  });

  test('a new deadline arms a new read', async () => {
    app.commands = { c1: intent() };
    server.commands = [intent()];
    render(DevicePage, { id: 'plug' });
    await vi.advanceTimersByTimeAsync(20_000);
    expect(server.reads).toBe(1);
    app.commands = { c1: intent({ sends: 3, deadline: iso(NOW + 30_000) }) };
    await settle();
    expect(status().textContent).toMatch(/^Turning off/);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(server.reads).toBe(2);
  });

  test('an intent that ends cancels its read', async () => {
    app.commands = { c1: intent() };
    render(DevicePage, { id: 'plug' });
    app.commands = { c1: intent({ status: 'applied', deadline: null, ended: iso(NOW + 1000) }) };
    await settle();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(server.reads).toBe(0);
  });

  test('leaving the page cancels its read', async () => {
    app.commands = { c1: intent() };
    const { unmount } = render(DevicePage, { id: 'plug' });
    unmount();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(server.reads).toBe(0);
  });
});

describe('the confirmation', () => {
  test('names the control when it is not the first', async () => {
    const asked: string[] = [];
    vi.stubGlobal('confirm', (m: string) => {
      asked.push(m);
      return false;
    });
    const d = plug();
    const [state] = d.properties as [Property];
    d.properties.push({
      ...state,
      property: 'metering_only_mode',
      name: 'metering_only_mode',
      label: 'Metering only mode',
    });
    d.state = { state: 'ON', metering_only_mode: 'OFF' };
    app.devices = { plug: d };
    render(DevicePage, { id: 'plug' });
    await fireEvent.click(screen.getByRole('button', { name: /^State: On/ }));
    await fireEvent.click(screen.getByRole('button', { name: /^Metering only mode: Off/ }));
    expect(asked).toEqual(['Turn Plug off?', 'Turn Metering only mode on for Plug?']);
    expect(server.posted).toBe(0);
  });
});

// docs/specs/transports.md, Assumptions: command controls need the transport's commands capability.
describe('the device transport', () => {
  test.each([
    ['lacks commands', [transportEntry({ capabilities: ['settings'] })]],
    ['is not enabled', []],
  ])('shows no controls when it %s', (_, transports) => {
    app.site = { ...app.site!, transports } as Site;
    render(DevicePage, { id: 'plug' });
    expect(screen.queryByRole('region', { name: 'Control' })).toBeNull();
  });
});

// docs/specs/reads-and-live-events.md, Behavior 2.
test('an intent the POST answers while a read is in flight outlives that read', async () => {
  vi.stubGlobal('confirm', () => true);
  render(DevicePage, { id: 'plug' });
  let answer!: () => void;
  server.held = new Promise((done) => (answer = done));
  const reading = app.loadCommands(); // built before the intent existed
  server.answer = { status: 'pending', intent: intent() };
  await fireEvent.click(screen.getByRole('button', { name: /State: On/ }));
  await settle();
  answer();
  await reading;
  expect(app.commands.c1?.status).toBe('pending');
});
