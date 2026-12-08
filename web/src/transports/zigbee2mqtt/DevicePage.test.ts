// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// Re-interview and reconfigure on the core's device page (docs/specs/z2m-maintenance.md, The
// controls): admins only, for a device Zigbee2MQTT lists, whatever `features.pairing` says.
import { fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../../lib/state.svelte';
import type { Device, Site, Transport } from '../../lib/types';
import DevicePage from '../../routes/Device.svelte';
import { testMe } from '../../testing/me';
import zigbee2mqttTransport from './index';
import { zigbee2mqtt } from './store.svelte';

vi.mock('../../designations/registry', () => ({ DESIGNATION_TYPES: {} }));
// jsdom has no canvas: uPlot is replaced by a stand-in that draws nothing.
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
// Reads never answer but the lists the page needs at once; writes never answer, so a test sees
// its control while the request is still running.
vi.mock('../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../lib/api')>()),
  get: (path: string) =>
    path.startsWith('/alert-events')
      ? Promise.resolve({ items: [] })
      : path.endsWith('/remote-settings') || path.endsWith('/automation')
        ? Promise.resolve([])
        : new Promise(() => {}),
  send: () => new Promise(() => {}),
}));

class NoResize {
  observe(): void {}
  disconnect(): void {}
}

const ENTRY: Transport = {
  kind: 'zigbee2mqtt',
  title: 'Zigbee2MQTT',
  experimental: false,
  capabilities: ['pairing', 'rename', 'remove', 'maintenance', 'raw_messages'],
  connected: true,
  upstream: 'online',
  facts: [],
  details: { permit_join: false, permit_join_end: null },
};

const device = (id: string): Device =>
  ({
    id,
    transport: 'zigbee2mqtt',
    friendly_name: id,
    label: id,
    location: null,
    type: 'EndDevice',
    model: 'SNZB-02WD',
    vendor: 'SONOFF',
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
    stored_label: null,
  }) as unknown as Device;

const site = (pairing: boolean, transports: Transport[] = [ENTRY]) =>
  ({
    timezone: 'UTC',
    device_settings_source: 'config',
    locations_source: 'config',
    features: { control: false, pairing, push: false },
    transports,
  }) as unknown as Site;
const shown = () =>
  screen.queryByRole('button', { name: 'Re-interview' }) !== null &&
  screen.queryByRole('button', { name: 'Reconfigure' }) !== null;
const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResize);
  app.devices = { a: device('a'), b: device('b') };
  app.transportModules = { zigbee2mqtt: zigbee2mqttTransport };
  zigbee2mqtt.maintenance = {};
});

afterEach(() => {
  vi.unstubAllGlobals();
  app.me = null;
  app.site = null;
});

describe('re-interview and reconfigure', () => {
  test('sit after Rename and before Device settings', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = { ...site(true), device_settings_source: 'database' } as unknown as Site;
    render(DevicePage, { id: 'a' });
    const follows = Node.DOCUMENT_POSITION_FOLLOWING;
    const rename = screen.getByRole('button', { name: 'Rename' });
    const reinterview = screen.getByRole('button', { name: 'Re-interview' });
    expect(rename.compareDocumentPosition(reinterview) & follows).toBeTruthy();
    expect(
      reinterview.compareDocumentPosition(screen.getByLabelText('Stale after')) & follows,
    ).toBeTruthy();
  });

  test('start over on another device, though a request on the first is still running', async () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true);
    const { rerender } = render(DevicePage, { id: 'a' });
    await fireEvent.click(screen.getByRole('button', { name: 'Re-interview' }));
    await settle();
    expect(screen.getByRole('button', { name: 'Interviewing…' })).toBeTruthy();

    await rerender({ id: 'b' });

    expect(
      (screen.getByRole('button', { name: 'Re-interview' }) as HTMLButtonElement).disabled,
    ).toBe(false);
    expect(screen.queryByText(/Re-interviewing/)).toBeNull();
  });

  test.each([true, false])('are shown to an admin with pairing %s', (pairing) => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(pairing);
    render(DevicePage, { id: 'a' });
    expect(shown()).toBe(true);
  });

  test.each(['operator', 'viewer'])('are not shown to an %s', (role) => {
    app.me = testMe([role], { units: 'celsius' });
    app.site = site(true);
    render(DevicePage, { id: 'a' });
    expect(screen.queryByRole('button', { name: 'Re-interview' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Reconfigure' })).toBeNull();
  });

  test('are not shown for a device Zigbee2MQTT no longer lists', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true);
    app.devices = { a: { ...device('a'), in_catalog: false } };
    render(DevicePage, { id: 'a' });
    expect(screen.queryByRole('button', { name: 'Re-interview' })).toBeNull();
    expect(screen.getByText("not in Zigbee2MQTT's device list")).toBeTruthy();
  });

  // docs/specs/transports.md, criterion 12.
  test('are not shown, nor rename, remove or raw messages, while Zigbee2MQTT is not enabled', () => {
    app.me = testMe(['admin'], { units: 'celsius' });
    app.site = site(true, []);
    render(DevicePage, { id: 'a' });
    for (const name of [
      'Re-interview',
      'Reconfigure',
      'Rename',
      'Show raw messages',
      'Remove device',
    ])
      expect(screen.queryByRole('button', { name })).toBeNull();
  });
});
