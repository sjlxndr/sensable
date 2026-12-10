// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import DeviceSettings from '../../../components/DeviceSettings.svelte';
import { app } from '../../../lib/state.svelte';
import type { Device, Property, Site } from '../../../lib/types';
import type { PoweredAppliance } from './types';

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    return Promise.resolve({});
  },
}));

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  unit,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
});

const plug = (designation: PoweredAppliance | null): Device => ({
  id: '0xplug',
  transport: 'probe',
  friendly_name: 'greenhouse_plug',
  label: 'Heater outlet',
  location: null,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog: true,
  availability: null,
  last_seen: null,
  properties: [
    { ...prop('state', 'binary'), group: 'switch' },
    prop('power', 'numeric', 'W'),
    prop('mode', 'enum'),
  ],
  state: {},
  stale_after: null,
  designation,
  card_properties: null,
  stored_label: null,
  firmware: null,
});

const heater: PoweredAppliance = {
  kind: 'powered_appliance',
  name: 'Heater',
  property: 'power',
  above: 50,
};
const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  sent.length = 0;
  app.site = { stale_after_default: '2h', device_settings_source: 'database' } as unknown as Site;
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

describe('designation', () => {
  test('sets a designation from a device without one', async () => {
    render(DeviceSettings, { device: plug(null) });
    expect((screen.getByLabelText('Designation kind') as HTMLSelectElement).value).toBe(
      'powered_appliance',
    );
    screen.getByText('What this device powers, named on charts that shade its running periods.');
    const props = screen.getByLabelText('Appliance property') as HTMLSelectElement;
    expect([...props.options].map((o) => o.value)).toEqual(['state', 'power']);
    await fireEvent.change(props, { target: { value: 'power' } });
    await fireEvent.input(screen.getByLabelText('Appliance name'), { target: { value: 'Heater' } });
    await fireEvent.input(screen.getByLabelText(/Running above/), { target: { value: '50' } });
    expect(screen.queryByRole('button', { name: 'Remove designation' })).toBeNull();
    await fireEvent.click(screen.getByRole('button', { name: 'Save designation' }));
    await settle();

    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: {
        designation: { kind: 'powered_appliance', name: 'Heater', property: 'power', above: 50 },
      },
    });
    expect(screen.getByRole('status').textContent).toContain('Designation saved.');
  });

  test('a reload that keeps the stored designation leaves an edit in progress', async () => {
    const { rerender } = render(DeviceSettings, { device: plug(heater) });
    const name = screen.getByLabelText('Appliance name') as HTMLInputElement;
    await fireEvent.input(name, { target: { value: 'Space heater' } });
    await rerender({ device: plug({ ...heater }) });
    expect(name.value).toBe('Space heater');
    await rerender({ device: plug({ ...heater, name: 'Pump' }) });
    expect(name.value).toBe('Pump');
  });

  test('a reload leaves the property picked for a new designation', async () => {
    const { rerender } = render(DeviceSettings, { device: plug(null) });
    const props = screen.getByLabelText('Appliance property') as HTMLSelectElement;
    await fireEvent.change(props, { target: { value: 'power' } });
    await rerender({ device: plug(null) });
    expect(props.value).toBe('power');
  });

  test('shows the designation held and removes it', async () => {
    render(DeviceSettings, { device: plug(heater) });
    expect((screen.getByLabelText('Appliance name') as HTMLInputElement).value).toBe('Heater');
    expect((screen.getByLabelText('Appliance property') as HTMLSelectElement).value).toBe('power');
    expect((screen.getByLabelText(/Running above \(W\)/) as HTMLInputElement).value).toBe('50');
    await fireEvent.click(screen.getByRole('button', { name: 'Remove designation' }));
    await settle();

    expect(sent.at(-1)).toEqual({
      method: 'PATCH',
      path: '/devices/0xplug/settings',
      body: { designation: null },
    });
  });
});
