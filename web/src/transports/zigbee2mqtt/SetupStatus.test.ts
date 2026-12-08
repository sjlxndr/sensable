// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// Re-interviews and reconfigures in the core's Set up devices section
// (docs/specs/maintenance-tracking.md, Behavior 15 and 16).
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import SetupDevices from '../../components/SetupDevices.svelte';
import { router } from '../../lib/router.svelte';
import { app } from '../../lib/state.svelte';
import type { Device, Me, Site, Transport } from '../../lib/types';
import zigbee2mqttTransport from './index';
import type { MaintenanceRequest } from './maintenance';
import { zigbee2mqtt } from './store.svelte';

vi.mock('../../designations/registry', () => ({ DESIGNATION_TYPES: {} }));
// The transport's maintenance list answers what `reads.maintenance` holds, and each read is
// counted.
const reads = vi.hoisted(() => ({ maintenance: [] as unknown[], count: 0 }));
vi.mock('../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../lib/api')>()),
  get: (path: string) => {
    if (path !== '/transports/zigbee2mqtt/maintenance')
      return Promise.resolve({ name: 'x', name_refs: [], id_label: null });
    reads.count++;
    return Promise.resolve(reads.maintenance);
  },
  send: () => Promise.resolve({}),
}));

const GREENHOUSE = { id: 'greenhouse', name: 'Greenhouse', parent: null };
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

const placed = {
  id: 'zigbee:0x00158d00000000ff',
  transport: 'zigbee2mqtt',
  friendly_name: 'greenhouse_th',
  label: 'Greenhouse sensor',
  location: GREENHOUSE,
  type: 'EndDevice',
  model: 'SNZB-02WD',
  vendor: 'SONOFF',
  in_catalog: true,
  properties: [],
  state: {},
  stale_after: null,
  designation: null,
  card_properties: null,
  stored_label: null,
} as unknown as Device;

const section = () => screen.getByRole('region', { name: 'Set up devices' });
const panel = (label: string) => screen.queryByRole('region', { name: `Set up ${label}` });
const settle = async () => {
  await new Promise((done) => setTimeout(done));
  await tick();
};

const request = (over: Partial<MaintenanceRequest> = {}): MaintenanceRequest => ({
  id: 'm1',
  device: placed.id,
  action: 'interview',
  status: 'pending',
  created: new Date(Date.now() - 1_000).toISOString(),
  deadline: new Date(Date.now() + 600_000).toISOString(),
  ended: null,
  error: null,
  ...over,
});
const ended = (status: 'ok' | 'error' | 'unknown', over: Partial<MaintenanceRequest> = {}) =>
  request({ status, deadline: null, ended: new Date().toISOString(), ...over });
const hold = (...rs: MaintenanceRequest[]) => {
  zigbee2mqtt.maintenance = Object.fromEntries(rs.map((r) => [r.id, r]));
};
const row = (label: string) =>
  screen.getByRole('button', { name: `Set up ${label}` }).closest('li') as HTMLElement;
const announced = () => within(section()).getAllByRole('status').at(-1)!.textContent;
const NO_WORD = 'No word from Sensable on this request; reload the page to check.';
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

beforeEach(() => {
  app.site = {
    locations: [GREENHOUSE],
    locations_source: 'database',
    device_settings_source: 'database',
    stale_after_default: '2h',
    // z2m-maintenance.md criterion 7: the maintenance controls do not depend on pairing.
    features: { control: false, pairing: false, push: false },
    transports: [ENTRY],
  } as unknown as Site;
  app.devicesLoaded = true;
  app.devices = { [placed.id]: placed };
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
  router.path = '/admin';
  app.me = { roles: ['admin'], prefs: { units: 'celsius' } } as unknown as Me;
  app.transportModules = { zigbee2mqtt: zigbee2mqttTransport };
  zigbee2mqtt.maintenance = {};
  reads.maintenance = [];
  reads.count = 0;
});

describe('re-interviews and reconfigures in the section', () => {
  test('lists a set-up device that has a request, and says every device is set up only when no row shows', async () => {
    render(SetupDevices);
    expect(screen.getByText('Every device is set up.')).toBeTruthy();
    hold(request());
    await tick();
    expect(within(row('Greenhouse sensor')).getByText('Re-interviewing…')).toBeTruthy();
    expect(screen.queryByText('Every device is set up.')).toBeNull();
  });

  test('neither lists nor reads while Zigbee2MQTT is not enabled', () => {
    app.site = { ...app.site!, transports: [] };
    hold(request());
    render(SetupDevices);
    expect(screen.getByText('Every device is set up.')).toBeTruthy();
    expect(screen.queryByText('Re-interviewing…')).toBeNull();
  });

  test.each([
    [request({ action: 'configure' }), 'Reconfiguring…'],
    [ended('ok'), 'Re-interviewed.'],
    [ended('ok', { action: 'configure' }), 'Reconfigured.'],
    [ended('error', { error: 'Boom' }), 'Re-interview failed: Zigbee2MQTT: Boom'],
    [ended('error'), 'Re-interview failed.'],
    [
      ended('unknown'),
      'No answer from Zigbee2MQTT; it may still be working on it, so wait before trying again. ' +
        'A battery device may be asleep: press its button just before you try.',
    ],
  ])('the row of a request %o reads %s', (r, line) => {
    hold(r);
    render(SetupDevices);
    expect(within(row('Greenhouse sensor')).getByText(line)).toBeTruthy();
  });

  test("shows the device's latest request", () => {
    hold(
      ended('ok', { id: 'old', created: new Date(Date.now() - 60_000).toISOString() }),
      ended('error', { id: 'new', action: 'configure', error: 'Boom' }),
    );
    render(SetupDevices);
    expect(
      within(row('Greenhouse sensor')).getByText('Reconfigure failed: Zigbee2MQTT: Boom'),
    ).toBeTruthy();
    expect(screen.queryByText('Re-interviewed.')).toBeNull();
  });

  test('announces a request it held as pending ending, once', async () => {
    hold(request());
    render(SetupDevices);
    expect(announced()).toBe('');
    hold(ended('error'));
    await settle();
    expect(announced()).toBe('Greenhouse sensor: Re-interview failed.');
    // The error text filling in changes the row, and is not announced again.
    hold(ended('error', { error: 'Boom' }));
    await settle();
    expect(
      within(row('Greenhouse sensor')).getByText('Re-interview failed: Zigbee2MQTT: Boom'),
    ).toBeTruthy();
    expect(announced()).toBe('Greenhouse sensor: Re-interview failed.');
  });

  test('does not announce a request that arrives already ended', async () => {
    render(SetupDevices);
    hold(ended('ok'));
    await settle();
    expect(within(row('Greenhouse sensor')).getByText('Re-interviewed.')).toBeTruthy();
    expect(announced()).toBe('');
  });

  test('reads once more 5 s after the deadline, then shows no word from Sensable', async () => {
    const r = request({ deadline: new Date(Date.now() - 5_000 + 150).toISOString() });
    hold(r);
    reads.maintenance = [r];
    render(SetupDevices);
    expect(within(row('Greenhouse sensor')).getByText('Re-interviewing…')).toBeTruthy();
    await wait(400);
    await settle();
    expect(reads.count).toBe(1);
    expect(within(row('Greenhouse sensor')).getByText(NO_WORD)).toBeTruthy();
  });

  test('shows no word from Sensable at once for a copy 5 s past its deadline, on load or later', async () => {
    hold(request({ deadline: new Date(Date.now() - 6_000).toISOString() }));
    const { unmount } = render(SetupDevices);
    expect(within(row('Greenhouse sensor')).getByText(NO_WORD)).toBeTruthy();
    unmount();

    // A copy a later read or reconnect brings, whose grace ended after the panel opened.
    zigbee2mqtt.maintenance = {};
    render(SetupDevices);
    await wait(300);
    hold(request({ deadline: new Date(Date.now() - 5_000 - 100).toISOString() }));
    await tick();
    expect(within(row('Greenhouse sensor')).getByText(NO_WORD)).toBeTruthy();
    expect(reads.count).toBe(0);
  });

  test('cancels the deadline read when the request ends', async () => {
    hold(request({ deadline: new Date(Date.now() - 5_000 + 150).toISOString() }));
    render(SetupDevices);
    hold(ended('ok'));
    await tick();
    await wait(400);
    expect(reads.count).toBe(0);
  });

  test('cancels the deadline read when it unmounts', async () => {
    hold(request({ deadline: new Date(Date.now() - 5_000 + 150).toISOString() }));
    const { unmount } = render(SetupDevices);
    unmount();
    await wait(400);
    expect(reads.count).toBe(0);
  });

  test('keeps the row after Done, and its open section shows no outcome', async () => {
    hold(ended('ok'));
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: 'Set up Greenhouse sensor' }));
    const p = panel('Greenhouse sensor')!;
    const controls = within(p).getByRole('button', { name: 'Re-interview' }).closest('div')!;
    expect(controls.parentElement!.querySelector('[role="status"]')!.textContent).toBe('');
    await fireEvent.click(within(p).getByRole('button', { name: 'Done' }));
    await settle();
    expect(within(row('Greenhouse sensor')).getByText('Re-interviewed.')).toBeTruthy();
  });

  test('puts Re-interview and Reconfigure after Rename and before the settings', async () => {
    hold(ended('ok'));
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: 'Set up Greenhouse sensor' }));
    const p = panel('Greenhouse sensor')!;
    const rename = within(p).getByRole('button', { name: 'Rename' });
    const reinterview = within(p).getByRole('button', { name: 'Re-interview' });
    expect(within(p).getByRole('button', { name: 'Reconfigure' })).toBeTruthy();
    const follows = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(rename.compareDocumentPosition(reinterview) & follows).toBeTruthy();
    expect(
      reinterview.compareDocumentPosition(within(p).getByLabelText('Stale after')) & follows,
    ).toBeTruthy();
  });
});
