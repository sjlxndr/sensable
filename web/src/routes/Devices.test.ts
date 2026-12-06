// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/devices-page.md, criteria 2, 3 and 10.
import { render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Site } from '../lib/types';
import DevicesPage from './Devices.svelte';

vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => Promise.resolve([]),
}));

const site = (pairing: boolean) =>
  ({
    locations: [],
    locations_source: 'database',
    device_settings_source: 'database',
    features: { control: false, pairing, push: false },
    bridge: { state: 'online', mqtt_connected: true, permit_join: false },
  }) as unknown as Site;

function device(id: string, label: string): Device {
  return {
    id,
    friendly_name: label,
    label,
    location: null,
    type: 'EndDevice',
    model: null,
    vendor: null,
    description: null,
    power_source: 'Battery',
    battery_powered: true,
    in_catalog: true,
    availability: 'online',
    last_seen: null,
    properties: [],
    state: {},
    stale_after: null,
    designation: null,
    card_properties: null,
    stored_label: label,
  };
}

const sections = () => screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent);

beforeEach(() => {
  app.site = site(true);
  app.me = null;
  app.devices = {};
  app.devicesLoaded = true;
  app.maintenance = {};
});

describe('the Devices page', () => {
  test('shows an admin the device sections in order, Pair devices while pairing is on', () => {
    app.me = testMe(['admin']);
    render(DevicesPage);
    expect(screen.getAllByRole('heading', { level: 1 }).map((h) => h.textContent)).toEqual([
      'Devices',
    ]);
    expect(sections()).toEqual([
      'Pair devices',
      'Set up devices',
      'All devices',
      'Device settings',
    ]);
  });

  test('leaves Pair devices out while pairing is off', () => {
    app.site = site(false);
    app.me = testMe(['admin']);
    render(DevicesPage);
    expect(sections()).toEqual(['Set up devices', 'All devices', 'Device settings']);
  });

  test.each([['viewer'], ['operator']] as const)('shows a %s the list alone', (role) => {
    app.me = testMe([role]);
    render(DevicesPage);
    expect(sections()).toEqual(['All devices']);
  });

  test('shows the list while the principal is not known', () => {
    render(DevicesPage);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Devices');
    expect(sections()).toEqual(['All devices']);
  });

  test('names each section by its heading', () => {
    app.me = testMe(['admin']);
    render(DevicesPage);
    for (const name of ['Pair devices', 'Set up devices', 'All devices', 'Device settings'])
      expect(screen.getByRole('region', { name })).toBeTruthy();
  });
});

describe('All devices', () => {
  test('lists a card per device, sorted by label, each a link to its page', () => {
    app.devices = {
      b: device('0xb', 'Greenhouse sensor'),
      a: device('0xa', 'Attic sensor'),
      c: device('0xc 1', 'Plug'),
    };
    render(DevicesPage);
    const list = screen.getByRole('region', { name: 'All devices' });
    const links = within(list).getAllByRole('link');
    expect(links.map((l) => l.getAttribute('href'))).toEqual([
      '/devices/0xa',
      '/devices/0xb',
      '/devices/0xc%201',
    ]);
    expect(links.map((l) => l.textContent)).toEqual([
      expect.stringContaining('Attic sensor'),
      expect.stringContaining('Greenhouse sensor'),
      expect.stringContaining('Plug'),
    ]);
    expect(within(list).queryByText('No devices yet.')).toBeNull();
  });

  test('says when there are none, once the list has loaded', () => {
    render(DevicesPage);
    const list = screen.getByRole('region', { name: 'All devices' });
    expect(within(list).getByText('No devices yet.')).toBeTruthy();
  });

  test('shows neither cards nor that sentence before the list loads', () => {
    app.devicesLoaded = false;
    render(DevicesPage);
    const list = screen.getByRole('region', { name: 'All devices' });
    expect(within(list).queryAllByRole('link')).toEqual([]);
    expect(within(list).queryByText('No devices yet.')).toBeNull();
  });
});
