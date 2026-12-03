// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/z2m-maintenance.md, The controls.
import { fireEvent, render, screen } from '@testing-library/svelte';
import { tick } from 'svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import type { Device } from '../lib/types';
import DeviceMaintenance from './DeviceMaintenance.svelte';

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

beforeEach(() => {
  pending.length = 0;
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
    ['Re-interview', 'interview', 'Interviewing…', 'Re-interviewing', 'Re-interviewed'],
    ['Reconfigure', 'configure', 'Reconfiguring…', 'Reconfiguring', 'Reconfigured'],
  ])(
    '%s sends its request and reports while it runs and when it is done',
    async (name, action, busy, running, done) => {
      render(DeviceMaintenance, { device: device() });
      const pressed = button(name);
      pressed.focus();
      await fireEvent.click(pressed);
      await settle();

      expect(pending.map((r) => [r.method, r.path])).toEqual([
        ['POST', `/devices/${encodeURIComponent(IEEE)}/${action}`],
      ]);
      expect(pressed.textContent?.trim()).toBe(busy);
      expect(button(busy).disabled).toBe(true);
      const other = name === 'Re-interview' ? 'Reconfigure' : 'Re-interview';
      expect(button(other).disabled).toBe(true);
      expect(status().textContent).toBe(`${running} Greenhouse sensor…`);

      pending[0]!.resolve(undefined);
      await settle();

      expect(status().textContent).toBe(`${done} Greenhouse sensor.`);
      expect(button(name).disabled).toBe(false);
      expect(button(other).disabled).toBe(false);
      expect(document.activeElement).toBe(button(name));
      expect(screen.queryByRole('alert')).toBeNull();
    },
  );

  test('show the error, keep focus on the pressed button, and clear it on a new attempt', async () => {
    render(DeviceMaintenance, { device: device() });
    await fireEvent.click(button('Reconfigure'));
    await settle();
    pending[0]!.reject(
      new ApiError(502, "Zigbee2MQTT: Device 'greenhouse_th' cannot be configured"),
    );
    await settle();

    expect(screen.getByRole('alert').textContent).toContain(
      "Zigbee2MQTT: Device 'greenhouse_th' cannot be configured",
    );
    expect(status().textContent).toBe('');
    expect(document.activeElement).toBe(button('Reconfigure'));

    await fireEvent.click(button('Re-interview'));
    await settle();
    expect(screen.queryByRole('alert')).toBeNull();
    pending[1]!.resolve(undefined);
    await settle();
    expect(document.activeElement).toBe(button('Re-interview'));
  });

  test('empty the status line before each request, so a repeated result is announced again', async () => {
    render(DeviceMaintenance, { device: device() });
    await fireEvent.click(button('Reconfigure'));
    await settle();
    pending[0]!.resolve(undefined);
    await settle();
    expect(status().textContent).toBe('Reconfigured Greenhouse sensor.');
    const line = status();
    const seen: string[] = [];
    const watch = new MutationObserver(() => seen.push(line.textContent ?? ''));
    watch.observe(line, { childList: true, characterData: true, subtree: true });

    await fireEvent.click(button('Reconfigure'));
    await settle();
    pending[1]!.resolve(undefined);
    await settle();
    watch.disconnect();

    expect(status()).toBe(line);
    expect(seen).toEqual([
      '',
      'Reconfiguring Greenhouse sensor…',
      'Reconfigured Greenhouse sensor.',
    ]);
  });

  test('name the device as it was labeled when the request was sent', async () => {
    const { rerender } = render(DeviceMaintenance, { device: device() });
    await fireEvent.click(button('Re-interview'));
    await settle();
    await rerender({ device: device({ label: 'Potting bench' }) });
    pending[0]!.resolve(undefined);
    await settle();
    expect(status().textContent).toBe('Re-interviewed Greenhouse sensor.');
  });
});
