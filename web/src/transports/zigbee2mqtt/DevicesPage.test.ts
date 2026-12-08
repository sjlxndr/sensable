// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The pairing card on the core's Devices page (ADR-0015, docs/specs/devices-page.md).
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../../lib/state.svelte';
import type { Site, Transport } from '../../lib/types';
import { testMe } from '../../testing/me';
import DevicesPage from '../../routes/Devices.svelte';
import zigbee2mqttTransport from './index';
import { zigbee2mqtt } from './store.svelte';

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
vi.mock('../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../lib/api')>()),
  get: () => Promise.resolve([]),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    return Promise.resolve({});
  },
}));

const entry = (details: Record<string, unknown>): Transport => ({
  kind: 'zigbee2mqtt',
  title: 'Zigbee2MQTT',
  experimental: false,
  capabilities: ['pairing', 'rename', 'remove', 'maintenance', 'raw_messages'],
  connected: true,
  upstream: 'online',
  facts: [],
  details,
});
const CLOSED = { permit_join: false, permit_join_end: null };

const site = (transports: Transport[]) =>
  ({
    locations: [],
    locations_source: 'database',
    device_settings_source: 'database',
    features: { control: false, pairing: true, push: false },
    transports,
  }) as unknown as Site;
const card = () => screen.getByRole('region', { name: 'Pair devices' });

beforeEach(() => {
  sent.length = 0;
  app.site = site([entry(CLOSED)]);
  app.me = testMe(['admin']);
  app.devices = {};
  app.devicesLoaded = true;
  app.transportModules = { zigbee2mqtt: zigbee2mqttTransport };
  zigbee2mqtt.joins = [];
});

describe('the pairing card', () => {
  test('comes first among the sections while pairing is on', () => {
    render(DevicesPage);
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Pair devices',
      'Set up devices',
      'All devices',
      'Device settings',
    ]);
  });

  test('is not shown while Zigbee2MQTT is not enabled (transports.md, criterion 12)', () => {
    app.site = site([]);
    render(DevicesPage);
    expect(screen.queryByRole('region', { name: 'Pair devices' })).toBeNull();
  });

  test('opens joining at the transport route', async () => {
    render(DevicesPage);
    await fireEvent.click(within(card()).getByRole('button', { name: 'Open joining' }));
    expect(sent).toEqual([
      {
        method: 'POST',
        path: '/transports/zigbee2mqtt/permit-join',
        body: { time: 120, device: null },
      },
    ]);
  });

  test("reads permit join from its entry's details, which a transport event replaces", async () => {
    const end = new Date(Date.now() + 90_000).toISOString();
    render(DevicesPage);
    expect(within(card()).queryByText('Joining open')).toBeNull();
    app.site!.transports[0] = entry({ permit_join: true, permit_join_end: end });
    await Promise.resolve();
    expect(within(card()).getByText('Joining open')).toBeTruthy();
    await fireEvent.click(within(card()).getByRole('button', { name: 'Close now' }));
    expect(sent.at(-1)).toMatchObject({
      method: 'DELETE',
      path: '/transports/zigbee2mqtt/permit-join',
    });
  });

  test('lists the devices seen joining', async () => {
    zigbee2mqtt.joins = [{ device: 'zigbee:0x1', name: 'new_plug', status: 'ready' }];
    render(DevicesPage);
    expect(within(card()).getByText('new_plug')).toBeTruthy();
    expect(within(card()).getByText('Ready')).toBeTruthy();
  });
});
