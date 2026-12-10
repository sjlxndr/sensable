// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The device page's Firmware section (docs/specs/firmware-updates.md, Behaviors 20 and 21).
import { fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import type { FirmwareRequest, FirmwareStatus } from '../lib/firmware';
import { app } from '../lib/state.svelte';
import type { Device, Site } from '../lib/types';
import { testMe } from '../testing/me';
import { transportEntry } from '../testing/transports';
import DeviceFirmware from './DeviceFirmware.svelte';

// Each request waits until the test answers it.
const pending = vi.hoisted(
  () =>
    [] as {
      method: string;
      path: string;
      resolve: (v: unknown) => void;
      reject: (e: Error) => void;
    }[],
);
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: (method: string, path: string) =>
    new Promise((resolve, reject) => pending.push({ method, path, resolve, reject })),
  get: (path: string) =>
    new Promise((resolve, reject) => pending.push({ method: 'GET', path, resolve, reject })),
}));

const ID = 'probe:plug';

const fw = (over: Partial<FirmwareStatus> = {}): FirmwareStatus => ({
  state: 'available',
  installed: '4101',
  available: '4103',
  progress: null,
  remaining: null,
  notes: '1. Optimized power consumption.\n<b>2.</b> Fixes.',
  source: 'https://raw.githubusercontent.com/Koenkk/zigbee-OTA/master/images/x.ota',
  ...over,
});

const device = (firmware: FirmwareStatus | null = fw()): Device =>
  ({
    id: ID,
    transport: 'probe',
    friendly_name: 'plug',
    label: 'Heater plug',
    battery_powered: false,
    in_catalog: true,
    state: {},
    firmware,
  }) as unknown as Device;

const request = (over: Partial<FirmwareRequest> = {}): FirmwareRequest => ({
  id: 'f1',
  device: ID,
  action: 'check',
  status: 'pending',
  created: '2026-12-09T10:00:00Z',
  deadline: '2026-12-09T10:10:00Z',
  ended: null,
  update_available: null,
  ...over,
});

function setup(roles: string[], flag = true, capabilities?: string[]): void {
  app.me = testMe(roles);
  const entry = transportEntry(capabilities ? { capabilities: capabilities as never } : {});
  app.site = {
    transports: [entry],
    features: { control: true, pairing: false, push: false, firmware: flag },
  } as unknown as Site;
}

// Twice: an answer can close the dialog, whose `close` event comes a task later.
const settle = async () => {
  for (let i = 0; i < 2; i++) {
    await new Promise((done) => setTimeout(done));
    await tick();
  }
};
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const status = () => screen.getByRole('status');

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  // A browser fires `close` in a task of its own, after the caller's code has run on.
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    setTimeout(() => this.dispatchEvent(new Event('close')));
  };
  pending.length = 0;
  app.firmwareRequests = {};
});

describe('what every role sees', () => {
  test.each([['viewer'], ['operator'], ['admin']])('a %s sees the status', (role) => {
    setup([role]);
    render(DeviceFirmware, { device: device() });
    expect(screen.getByRole('heading', { name: 'Firmware' })).toBeTruthy();
    expect(screen.getByText('4101')).toBeTruthy();
    expect(screen.getByText('4103')).toBeTruthy();
    expect(screen.getByText('Update available')).toBeTruthy();
  });

  test('release notes are text, never markup', () => {
    setup(['viewer']);
    const { container } = render(DeviceFirmware, { device: device() });
    expect(container.querySelector('b')).toBeNull();
    expect(container.textContent).toContain('<b>2.</b> Fixes.');
  });

  test('the source is a link only when it starts with https://', () => {
    setup(['viewer']);
    const { unmount } = render(DeviceFirmware, { device: device() });
    const link = screen.getByRole('link') as HTMLAnchorElement;
    expect(link.href).toBe(fw().source);
    unmount();
    for (const source of ['http://example.com/x.ota', 'javascript:alert(1)', '/local.ota']) {
      const { container, unmount: done } = render(DeviceFirmware, {
        device: device(fw({ source })),
      });
      expect(container.querySelector('a')).toBeNull();
      expect(container.textContent).toContain(source);
      done();
    }
  });

  test('progress while updating', () => {
    setup(['viewer']);
    render(DeviceFirmware, {
      device: device(fw({ state: 'updating', progress: 37, remaining: 240 })),
    });
    expect(screen.getByText('Updating: 37%, about 4 min left')).toBeTruthy();
  });

  test('a device with no status: admins see why, others see nothing', () => {
    setup(['admin']);
    const { unmount } = render(DeviceFirmware, { device: device(null) });
    expect(screen.getByText('This device has reported no firmware information.')).toBeTruthy();
    unmount();
    setup(['operator']);
    const { container } = render(DeviceFirmware, { device: device(null) });
    expect(container.textContent?.trim()).toBe('');
  });

  test('nothing for a transport without firmware', () => {
    setup(['admin'], true, ['commands']);
    const { container } = render(DeviceFirmware, { device: device() });
    expect(container.textContent?.trim()).toBe('');
  });

  test('a live firmware status changes the section', async () => {
    setup(['viewer']);
    const { rerender } = render(DeviceFirmware, { device: device() });
    await rerender({
      device: device(fw({ state: 'current', installed: '4103', available: null })),
    });
    expect(screen.getByText('Up to date')).toBeTruthy();
  });
});

describe('the controls', () => {
  test('only for admins with the flag on', () => {
    for (const [roles, flag] of [
      [['operator'], true],
      [['viewer'], true],
      [['admin'], false],
    ] as const) {
      setup([...roles], flag);
      const { unmount } = render(DeviceFirmware, { device: device() });
      expect(screen.queryByRole('button')).toBeNull();
      unmount();
    }
  });

  test('check always; update only while available', () => {
    setup(['admin']);
    const { unmount } = render(DeviceFirmware, { device: device() });
    expect(button('Check for update')).toBeTruthy();
    expect(button('Update firmware')).toBeTruthy();
    unmount();
    for (const state of ['current', 'scheduled', 'updating'] as const) {
      const { unmount: done } = render(DeviceFirmware, { device: device(fw({ state })) });
      expect(button('Check for update')).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Update firmware' })).toBeNull();
      done();
    }
    // With no status, the check is still offered.
    render(DeviceFirmware, { device: device(null) });
    expect(button('Check for update')).toBeTruthy();
  });

  test('check posts and holds the request', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Check for update'));
    expect(pending.map((p) => [p.method, p.path])).toEqual([
      ['POST', `/devices/${encodeURIComponent(ID)}/firmware/check`],
    ]);
    expect(button('Check for update').disabled).toBe(true);
    pending[0]!.resolve(request());
    await settle();
    expect(app.firmwareRequests.f1?.status).toBe('pending');
    expect(status().textContent).toBe('Checking for an update…');
    expect(button('Check for update').disabled).toBe(true);
    expect(button('Update firmware').disabled).toBe(true);
  });

  test('a failed POST shows the API detail in an alert', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Check for update'));
    pending[0]!.reject(new ApiError(503, 'Zigbee2MQTT is not connected'));
    await settle();
    expect(screen.getByRole('alert').textContent).toBe('Zigbee2MQTT is not connected');
    expect(button('Check for update').disabled).toBe(false);
  });

  test.each([
    [request({ status: 'ok', deadline: null, update_available: true }), 'Check: update available'],
    [
      request({ action: 'update', status: 'error', deadline: null, error: 'no answer' }),
      'Failed: no answer',
    ],
    [
      request({ action: 'update', status: 'unknown', deadline: null }),
      'No answer within 3 hours: see the status above.',
    ],
  ])('the status line announces %o', (r, text) => {
    setup(['admin']);
    app.firmwareRequests = { [r.id]: r };
    render(DeviceFirmware, { device: device() });
    expect(status().textContent).toBe(text);
  });
});

describe('the confirmation', () => {
  test('asks first, with focus on Cancel', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Update firmware'));
    const dialog = screen.getByRole('dialog');
    expect(dialog.textContent).toContain(
      'Update the firmware of Heater plug from 4101 to 4103? It can take up to 100 minutes. A ' +
        'battery device must be woken just before. If the update fails, the device may need to ' +
        'be reflashed by hand.',
    );
    expect(document.activeElement).toBe(button('Cancel'));
    expect(pending).toEqual([]);
  });

  test('Cancel sends nothing and returns focus to Update firmware', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Update firmware'));
    await fireEvent.click(button('Cancel'));
    await settle();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(pending).toEqual([]);
    expect(document.activeElement).toBe(button('Update firmware'));
  });

  test('Update posts once and moves focus to the status line', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Update firmware'));
    await fireEvent.click(button('Update'));
    expect(button('Update').disabled).toBe(true);
    await fireEvent.click(button('Update'));
    expect(pending.map((p) => [p.method, p.path])).toEqual([
      ['POST', `/devices/${encodeURIComponent(ID)}/firmware/update`],
    ]);
    pending[0]!.resolve(request({ id: 'f2', action: 'update' }));
    await settle();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(status().getAttribute('tabindex')).toBe('-1');
    expect(document.activeElement).toBe(status());
    expect(status().textContent).toBe('Updating firmware…');
  });

  test('a failed Update shows the detail and moves focus to the status line', async () => {
    setup(['admin']);
    render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Update firmware'));
    await fireEvent.click(button('Update'));
    pending[0]!.reject(new ApiError(409, 'This device is already updating'));
    await settle();
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.getByRole('alert').textContent).toBe('This device is already updating');
    expect(document.activeElement).toBe(status());
  });

  test('when Update firmware is gone as the dialog closes, focus goes to the status line', async () => {
    setup(['admin']);
    const { rerender } = render(DeviceFirmware, { device: device() });
    await fireEvent.click(button('Update firmware'));
    await rerender({ device: device(fw({ state: 'current' })) });
    await fireEvent.click(button('Cancel'));
    await settle();
    expect(document.activeElement).toBe(status());
  });
});

// docs/specs/reads-and-live-events.md, Behavior 2.
test('a request the POST answers while a read is in flight outlives that read', async () => {
  setup(['admin']);
  render(DeviceFirmware, { device: device() });
  const reading = app.loadFirmware();
  await fireEvent.click(button('Check for update'));
  const [read, post] = pending;
  expect([read!.method, post!.method]).toEqual(['GET', 'POST']);
  post!.resolve(request());
  await settle();
  read!.resolve([]); // built before the request existed
  await reading;
  expect(app.firmwareRequests.f1?.status).toBe('pending');
});

test('a POST answered after its request ended keeps the ending', async () => {
  setup(['admin']);
  render(DeviceFirmware, { device: device() });
  await fireEvent.click(button('Check for update'));
  app.holdFirmwareRequest(request({ status: 'ok', deadline: null, ended: '2026-12-09T10:00:05Z' }));
  pending[0]!.resolve(request());
  await settle();
  expect(app.firmwareRequests.f1?.status).toBe('ok');
});
