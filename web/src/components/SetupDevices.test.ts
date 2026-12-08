// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { router } from '../lib/router.svelte';
import { app } from '../lib/state.svelte';
import type { MaintenanceRequest } from '../lib/maintenance';
import type { Device, Me, Site } from '../lib/types';
import SetupDevices from './SetupDevices.svelte';

vi.mock('../designations/registry', () => ({ DESIGNATION_TYPES: {} }));
// `GET /maintenance` answers what `reads.maintenance` holds, and each read is counted.
const reads = vi.hoisted(() => ({ maintenance: [] as unknown[], count: 0 }));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) => {
    if (path !== '/maintenance')
      return Promise.resolve({ name: 'x', name_refs: [], id_label: null });
    reads.count++;
    return Promise.resolve(reads.maintenance);
  },
  send: () => Promise.resolve({}),
}));

const GREENHOUSE = { id: 'greenhouse', name: 'Greenhouse', parent: null };
const NEW = '0x00158d0000000001';
const OTHER = '0x00158d0000000002';

const device = (over: Partial<Device>): Device =>
  ({
    id: NEW,
    friendly_name: NEW,
    label: NEW,
    location: null,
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
    ...over,
  }) as Device;

const placed = device({
  id: '0x00158d00000000ff',
  friendly_name: 'greenhouse_th',
  label: 'Greenhouse sensor',
  location: GREENHOUSE,
});

const site = (locations: 'config' | 'database', settings: 'config' | 'database') =>
  ({
    locations: [GREENHOUSE],
    locations_source: locations,
    device_settings_source: settings,
    stale_after_default: '2h',
    // z2m-maintenance.md criterion 7: the maintenance controls do not depend on pairing.
    features: { control: false, pairing: false, push: false },
  }) as unknown as Site;

const setDevices = (...ds: Device[]) => {
  app.devices = Object.fromEntries(ds.map((d) => [d.id, d]));
};
const section = () => screen.getByRole('region', { name: 'Set up devices' });
const heading = () => screen.getByRole('heading', { name: 'Set up devices' });
const panel = (label: string) => screen.queryByRole('region', { name: `Set up ${label}` });
const settle = async () => {
  await new Promise((done) => setTimeout(done));
  await tick();
};

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
  };
  app.site = site('database', 'database');
  app.devicesLoaded = true;
  setDevices(placed, device({}));
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
  router.path = '/admin';
  app.me = { roles: ['admin'], prefs: { units: 'celsius' } } as unknown as Me;
  app.maintenance = {};
  reads.maintenance = [];
  reads.count = 0;
});

describe('the Set up devices section', () => {
  test('shows only its heading until the device list has loaded', () => {
    app.devicesLoaded = false;
    setDevices();
    render(SetupDevices);
    expect(heading()).toBeTruthy();
    expect(within(section()).queryByRole('list')).toBeNull();
    expect(screen.queryByText('Every device is set up.')).toBeNull();
  });

  test('says every device is set up when none is listed', () => {
    setDevices(placed);
    render(SetupDevices);
    expect(screen.getByText('Every device is set up.')).toBeTruthy();
  });

  test('lists each device not yet set up, with its reasons as text', () => {
    setDevices(placed, device({}), device({ id: OTHER, friendly_name: 'shed_th', label: 'Shed' }));
    render(SetupDevices);
    const rows = within(section()).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    expect(rows[0]!.textContent).toContain(NEW);
    expect(rows[0]!.textContent).toContain('SONOFF SNZB-02WD');
    expect(rows[0]!.textContent).toContain('Named by its address');
    expect(rows[0]!.textContent).toContain('No location');
    expect(rows[1]!.textContent).toContain('No location');
    expect(rows[1]!.textContent).not.toContain('Named by its address');
    expect(screen.getByRole('button', { name: `Set up ${NEW}` })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Set up Shed' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Set up Greenhouse sensor' })).toBeNull();
  });
});

describe("a device's panel", () => {
  test('holds every control while both are managed in Sensable, and takes focus', async () => {
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    const p = panel(NEW)!;
    expect(document.activeElement).toBe(within(p).getByRole('heading', { name: `Set up ${NEW}` }));
    expect(within(p).getByLabelText('Location')).toBeTruthy();
    const rename = within(p).getByRole('button', { name: 'Rename' });
    const reinterview = within(p).getByRole('button', { name: 'Re-interview' });
    const stale = within(p).getByLabelText('Stale after');
    expect(within(p).getByRole('button', { name: 'Reconfigure' })).toBeTruthy();
    // docs/specs/z2m-maintenance.md: after the rename, before the settings.
    const follows = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(rename.compareDocumentPosition(reinterview) & follows).toBeTruthy();
    expect(reinterview.compareDocumentPosition(stale) & follows).toBeTruthy();
    const link = within(p).getByRole('link', { name: `Open ${NEW}'s page` });
    expect(link.getAttribute('href')).toBe(`/devices/${encodeURIComponent(NEW)}`);
    expect(within(p).getByRole('button', { name: 'Done' })).toBeTruthy();
  });

  test('leaves out location and settings while they are read from config', async () => {
    app.site = site('config', 'config');
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    const p = panel(NEW)!;
    expect(within(p).queryByLabelText('Location')).toBeNull();
    expect(within(p).queryByLabelText('Stale after')).toBeNull();
    expect(within(p).getByRole('button', { name: 'Rename' })).toBeTruthy();
    expect(within(p).getByRole('button', { name: 'Re-interview' })).toBeTruthy();
    expect(within(p).getByRole('button', { name: 'Reconfigure' })).toBeTruthy();
  });

  test.each([
    ['database', 'config'],
    ['config', 'database'],
  ] as const)(
    'with locations from %s and settings from %s, holds what each allows',
    async (l, s) => {
      app.site = site(l, s);
      render(SetupDevices);
      await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
      const p = panel(NEW)!;
      expect(within(p).queryByLabelText('Location') !== null).toBe(l === 'database');
      expect(within(p).queryByLabelText('Stale after') !== null).toBe(s === 'database');
      expect(within(p).getByRole('button', { name: 'Rename' })).toBeTruthy();
    },
  );

  test('keeps focus on a control whose row a rename moves (#128)', async () => {
    const THIRD = '0x00158d0000000003';
    const third = device({ id: THIRD, friendly_name: THIRD, label: THIRD });
    const other = device({ id: OTHER, friendly_name: OTHER, label: OTHER });
    setDevices(device({}), other, third);
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    within(panel(NEW)!).getByRole('button', { name: 'Rename' }).focus();
    setDevices(other, third, device({ friendly_name: 'zz_focus', label: 'zz_focus' }));
    await tick();
    const items = within(section()).getAllByRole('listitem');
    expect(within(items.at(-1)!).getByRole('region', { name: 'Set up zz_focus' })).toBeTruthy();
    const rename = within(panel('zz_focus')!).getByRole('button', { name: 'Rename' });
    expect(document.activeElement).toBe(rename);
  });

  test('opening another closes the first', async () => {
    setDevices(device({}), device({ id: OTHER, friendly_name: 'shed_th', label: 'Shed' }));
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    await fireEvent.click(screen.getByRole('button', { name: 'Set up Shed' }));
    expect(panel(NEW)).toBeNull();
    expect(panel('Shed')).toBeTruthy();
  });

  test('stays while its device is set up, and Done announces it', async () => {
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    setDevices(
      placed,
      device({ friendly_name: 'potting_th', label: 'Potting sensor', location: GREENHOUSE }),
    );
    await tick();
    const p = panel('Potting sensor')!;
    expect(p).toBeTruthy();
    await fireEvent.click(within(p).getByRole('button', { name: 'Done' }));
    await settle();
    expect(panel('Potting sensor')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Set up Potting sensor' })).toBeNull();
    expect(document.activeElement).toBe(heading());
    expect(within(section()).getByRole('status').textContent).toBe('Potting sensor is set up.');
  });

  test('Done on a device still listed returns focus to its button, announcing nothing', async () => {
    render(SetupDevices);
    const opener = screen.getByRole('button', { name: `Set up ${NEW}` });
    await fireEvent.click(opener);
    await fireEvent.click(within(panel(NEW)!).getByRole('button', { name: 'Done' }));
    await tick();
    expect(panel(NEW)).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole('button', { name: `Set up ${NEW}` }));
    expect(within(section()).getByRole('status').textContent).toBe('');
  });

  test('hiding stays on the page and announces from the section', async () => {
    vi.mocked(app.reloadSite).mockImplementation(async () => setDevices(placed));
    const go = vi.spyOn(router, 'go');
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    await fireEvent.click(within(panel(NEW)!).getByRole('button', { name: 'Hide device' }));
    await fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Hide' }));
    await settle();
    expect(go).not.toHaveBeenCalled();
    expect(panel(NEW)).toBeNull();
    expect(screen.queryByLabelText('Stale after')).toBeNull();
    expect(document.activeElement).toBe(heading());
    expect(within(section()).getByRole('status').textContent).toBe(
      `${NEW} is hidden. Unhide it under Device settings.`,
    );
  });

  test('closes when its device leaves the device list', async () => {
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    setDevices(placed);
    await tick();
    expect(panel(NEW)).toBeNull();
    expect(document.activeElement).toBe(heading());
    expect(within(section()).getByRole('status').textContent).toBe('');
  });

  test('closes when Zigbee2MQTT stops listing its device', async () => {
    render(SetupDevices);
    await fireEvent.click(screen.getByRole('button', { name: `Set up ${NEW}` }));
    setDevices(placed, device({ in_catalog: false }));
    await tick();
    expect(panel(NEW)).toBeNull();
    expect(document.activeElement).toBe(heading());
  });
});

// docs/specs/maintenance-tracking.md, Behavior 15 and 16.
describe('re-interviews and reconfigures in the section', () => {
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
    app.maintenance = Object.fromEntries(rs.map((r) => [r.id, r]));
  };
  const row = (label: string) =>
    screen.getByRole('button', { name: `Set up ${label}` }).closest('li') as HTMLElement;
  const announced = () => within(section()).getAllByRole('status').at(-1)!.textContent;
  const NO_WORD = 'No word from Sensable on this request; reload the page to check.';
  const wait = (ms: number) => new Promise((done) => setTimeout(done, ms));

  test('lists a set-up device that has a request, and says every device is set up only when no row shows', async () => {
    setDevices(placed);
    render(SetupDevices);
    expect(screen.getByText('Every device is set up.')).toBeTruthy();
    hold(request());
    await tick();
    expect(within(row('Greenhouse sensor')).getByText('Re-interviewing…')).toBeTruthy();
    expect(screen.queryByText('Every device is set up.')).toBeNull();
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
    app.maintenance = {};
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
    setDevices(placed);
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
});
