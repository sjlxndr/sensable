// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/z2m-maintenance.md, The controls, as amended by docs/specs/maintenance-tracking.md
// (Behavior 15, 17 and 18).
import { fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError } from '../../lib/api';
import { app } from '../../lib/state.svelte';
import type { Device } from '../../lib/types';
import { testMe } from '../../testing/me';
import DeviceMaintenance from './DeviceMaintenance.svelte';
import type { MaintenanceRequest } from './maintenance';
import { zigbee2mqtt } from './store.svelte';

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
vi.mock('../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../lib/api')>()),
  send: (method: string, path: string) =>
    new Promise((resolve, reject) => pending.push({ method, path, resolve, reject })),
  get: (path: string) =>
    new Promise((resolve, reject) => pending.push({ method: 'GET', path, resolve, reject })),
}));

const IEEE = '0x00158d0000000001';

const device = (over: Partial<Device> = {}): Device =>
  ({
    id: IEEE,
    friendly_name: 'greenhouse_th',
    label: 'Greenhouse sensor',
    power_source: 'Mains (single phase)',
    battery_powered: false,
    in_catalog: true,
    ...over,
  }) as Device;

const settle = async () => {
  await new Promise((done) => setTimeout(done));
  await tick();
};
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement;
const status = () => screen.getByRole('status');

const request = (over: Partial<MaintenanceRequest> = {}): MaintenanceRequest => ({
  id: 'm1',
  device: IEEE,
  action: 'interview',
  status: 'pending',
  created: '2026-12-03T10:00:00Z',
  deadline: '2026-12-03T10:10:00Z',
  ended: null,
  error: null,
  ...over,
});
const ended = (status: 'ok' | 'error' | 'unknown', over: Partial<MaintenanceRequest> = {}) =>
  request({ status, deadline: null, ended: '2026-12-03T10:00:02Z', ...over });
const hold = (...rs: MaintenanceRequest[]) => {
  zigbee2mqtt.maintenance = Object.fromEntries(rs.map((r) => [r.id, r]));
};

beforeEach(() => {
  pending.length = 0;
  zigbee2mqtt.maintenance = {};
  app.me = null;
});

describe('the maintenance controls', () => {
  test('offer both buttons, their help, and an empty status line', () => {
    render(DeviceMaintenance, { device: device() });
    expect(button('Re-interview')).toBeTruthy();
    expect(button('Reconfigure')).toBeTruthy();
    expect(screen.getByText(/Re-interview asks the device what it is again/)).toBeTruthy();
    expect(status().textContent).toBe('');
    expect(screen.queryByText(/runs on a battery/)).toBeNull();
  });

  test('tell a battery-powered device to be woken first', () => {
    render(DeviceMaintenance, { device: device({ power_source: null, battery_powered: true }) });
    expect(
      screen.getByText(
        'Greenhouse sensor runs on a battery and may be asleep: press its button just before you start.',
      ),
    ).toBeTruthy();
  });

  test.each([
    ['Re-interview', 'interview', 'Interviewing…'],
    ['Reconfigure', 'configure', 'Reconfiguring…'],
  ])(
    '%s sends its request, busy until it answers, and says nothing while it is pending',
    async (name, action, busy) => {
      render(DeviceMaintenance, { device: device() });
      const pressed = button(name);
      pressed.focus();
      await fireEvent.click(pressed);
      await settle();

      expect(pending.map((r) => [r.method, r.path])).toEqual([
        ['POST', `/transports/zigbee2mqtt/devices/${encodeURIComponent(IEEE)}/${action}`],
      ]);
      expect(pressed.textContent?.trim()).toBe(busy);
      expect(button(busy).disabled).toBe(true);
      const other = name === 'Re-interview' ? 'Reconfigure' : 'Re-interview';
      expect(button(other).disabled).toBe(true);
      expect(status().textContent).toBe('');

      const answer = request({ action: action as 'interview' | 'configure' });
      pending[0]!.resolve(answer);
      await settle();

      // The answer is held, pending, and the buttons are free again.
      expect(zigbee2mqtt.maintenance.m1?.status).toBe('pending');
      expect(status().textContent).toBe('');
      expect(button(name).disabled).toBe(false);
      expect(button(other).disabled).toBe(false);
      expect(document.activeElement).toBe(button(name));
      expect(screen.queryByRole('alert')).toBeNull();
    },
  );

  test('stay enabled while a request for the device is pending, and a press sends another', async () => {
    hold(request());
    render(DeviceMaintenance, { device: device() });
    expect(button('Re-interview').disabled).toBe(false);
    expect(button('Reconfigure').disabled).toBe(false);
    await fireEvent.click(button('Reconfigure'));
    await settle();
    expect(pending).toHaveLength(1);
  });

  test.each([
    [ended('ok'), 'Re-interviewed Greenhouse sensor.'],
    [ended('ok', { action: 'configure' }), 'Reconfigured Greenhouse sensor.'],
    [
      ended('error', { error: 'Boom' }),
      'Re-interview of Greenhouse sensor failed: Zigbee2MQTT: Boom',
    ],
    [
      ended('error', { action: 'configure', error: 'Boom' }),
      'Reconfigure of Greenhouse sensor failed: Zigbee2MQTT: Boom',
    ],
    [ended('error'), 'Re-interview of Greenhouse sensor failed.'],
    [
      ended('unknown'),
      'No answer from Zigbee2MQTT to the re-interview of Greenhouse sensor; it may still be ' +
        'working on it, so wait before trying again. A battery device may be asleep: press its ' +
        'button just before you try.',
    ],
  ])('show an ended request %o in the status line as %s, never the alert', (r, line) => {
    hold(r);
    render(DeviceMaintenance, { device: device() });
    expect(status().textContent).toBe(line);
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test("show only the device's latest request, and nothing while it is pending", async () => {
    hold(
      ended('ok'),
      ended('ok', { id: 'other', device: '0xother', created: '2026-12-03T11:00:00Z' }),
    );
    render(DeviceMaintenance, { device: device() });
    expect(status().textContent).toBe('Re-interviewed Greenhouse sensor.');
    const line = status();
    const seen: string[] = [];
    const watch = new MutationObserver(() => seen.push(line.textContent ?? ''));
    watch.observe(line, { childList: true, characterData: true, subtree: true });

    hold(ended('ok'), request({ id: 'm2', created: '2026-12-03T10:05:00Z' }));
    await tick();
    expect(status().textContent).toBe('');
    hold(ended('ok'), ended('ok', { id: 'm2', created: '2026-12-03T10:05:00Z' }));
    await tick();
    watch.disconnect();

    // The same result twice is announced twice: the pending request empties the line between.
    expect(status()).toBe(line);
    expect(seen).toEqual(['', 'Re-interviewed Greenhouse sensor.']);
  });

  test('name the device by its label now', async () => {
    hold(ended('ok'));
    const { rerender } = render(DeviceMaintenance, { device: device() });
    await rerender({ device: device({ label: 'Potting bench' }) });
    expect(status().textContent).toBe('Re-interviewed Potting bench.');
  });

  test('show no outcome when told not to', () => {
    hold(ended('error', { error: 'Boom' }));
    render(DeviceMaintenance, { device: device(), outcome: false });
    expect(status().textContent).toBe('');
  });

  test("show a failed POST's detail in the alert, keep focus, and clear it on a new press", async () => {
    render(DeviceMaintenance, { device: device() });
    await fireEvent.click(button('Reconfigure'));
    await settle();
    pending[0]!.reject(
      new ApiError(
        409,
        'Zigbee2MQTT is still working on a re-interview or reconfigure of this device: wait for it to finish.',
      ),
    );
    await settle();

    expect(screen.getByRole('alert').textContent).toContain(
      'Zigbee2MQTT is still working on a re-interview or reconfigure of this device',
    );
    expect(status().textContent).toBe('');
    expect(document.activeElement).toBe(button('Reconfigure'));

    await fireEvent.click(button('Re-interview'));
    await settle();
    expect(screen.queryByRole('alert')).toBeNull();
    pending[1]!.resolve(request());
    await settle();
    expect(document.activeElement).toBe(button('Re-interview'));
  });
});

// docs/specs/reads-and-live-events.md, Behavior 2.
test('a request the POST answers while a read is in flight outlives that read', async () => {
  app.me = testMe(['admin']);
  render(DeviceMaintenance, { device: device() });
  const reading = zigbee2mqtt.load();
  await fireEvent.click(button('Re-interview'));
  await settle();
  const [read, post] = pending;
  expect([read!.method, post!.method]).toEqual(['GET', 'POST']);
  post!.resolve(request());
  await settle();
  read!.resolve([]); // built before the request existed
  await reading;
  expect(zigbee2mqtt.maintenance.m1?.status).toBe('pending');
});
