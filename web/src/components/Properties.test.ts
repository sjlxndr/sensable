// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The device page's Properties section (docs/specs/transports.md, criterion 37).
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { tick } from 'svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Device, Property } from '../lib/types';
import { testMe } from '../testing/me';
import Properties from './Properties.svelte';

const sent = vi.hoisted(() => ({
  calls: [] as [string, string, unknown][],
  refuse: null as string | null,
}));
vi.mock('../lib/api', async (actual) => {
  const api = await actual<typeof import('../lib/api')>();
  return {
    ...api,
    send: (method: string, path: string, body?: unknown) => {
      sent.calls.push([method, path, body]);
      return sent.refuse ? Promise.reject(new api.ApiError(422, sent.refuse)) : Promise.resolve({});
    },
  };
});

function prop(property: string, over: Partial<Property> = {}): Property {
  return {
    property,
    source: 'self-description',
    type: 'numeric',
    name: property,
    access: 1,
    writable: false,
    diagnostic: false,
    derived: false,
    ...over,
  };
}

function device(over: Partial<Device> = {}): Device {
  return {
    id: 'probe:t1',
    transport: 'probe',
    friendly_name: 't1',
    in_catalog: true,
    properties: [
      prop('temperature', { label: 'Temperature', unit: '°C', value_min: -40, value_max: 80 }),
      prop('co2', { source: 'inference', unit: 'ppm', override: { unit: 'ppm' } }),
      prop('dew_point', { source: 'derived', derived: true, unit: '°C' }),
    ],
    ...over,
  } as Device;
}

const row = (name: string) => screen.getByRole('row', { name: new RegExp(`^${name}`) });

beforeEach(() => {
  sent.calls = [];
  sent.refuse = null;
  app.me = testMe(['admin']);
});

afterEach(() => {
  app.me = null;
});

test("lists each property's spec and layer to a viewer, with no Edit", () => {
  app.me = testMe(['viewer']);
  render(Properties, { device: device() });
  expect(
    within(row('Temperature'))
      .getAllByRole('cell')
      .map((c) => c.textContent),
  ).toEqual(['numeric', '°C', '-40 to 80', 'No', 'Device']);
  expect(within(row('co2')).getByText('Override, over Inferred')).toBeTruthy();
  expect(within(row('dew_point')).getByText('Derived')).toBeTruthy();
  expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull();
});

test('offers an admin Edit on each property that is not derived', () => {
  render(Properties, { device: device() });
  expect(screen.getByRole('button', { name: 'Edit Temperature' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Edit co2' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Edit dew_point' })).toBeNull();
});

test('offers no Edit for a device its transport does not list', () => {
  render(Properties, { device: device({ in_catalog: false }) });
  expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull();
});

test('sends only the fields the admin set', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  const form = screen.getByRole('form', { name: 'Override Temperature' });
  const label = within(form).getByRole('group', { name: 'Label' });
  await fireEvent.click(within(label).getByRole('checkbox', { name: 'Override' }));
  await fireEvent.input(within(label).getByRole('textbox', { name: 'Label' }), {
    target: { value: 'Soil' },
  });
  const unit = within(form).getByRole('group', { name: 'Unit' });
  await fireEvent.click(within(unit).getByRole('checkbox', { name: 'Override' }));
  await fireEvent.input(within(unit).getByRole('textbox', { name: 'Unit' }), {
    target: { value: '' },
  });
  await fireEvent.click(within(form).getByRole('button', { name: 'Save' }));
  expect(sent.calls).toEqual([
    ['PUT', '/devices/probe%3At1/properties/temperature/override', { label: 'Soil', unit: null }],
  ]);
});

test('shows each field not set as coming from its layer', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  const unit = screen.getByRole('group', { name: 'Unit' });
  expect(within(unit).getByText('From Device: °C')).toBeTruthy();
});

test('clears an existing override, and offers no Clear where there is none', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  expect(screen.queryByRole('button', { name: 'Clear override' })).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Edit co2' }));
  const form = screen.getByRole('form', { name: 'Override co2' });
  expect(
    within(within(form).getByRole('group', { name: 'Unit' })).getByRole('checkbox'),
  ).toHaveProperty('checked', true);
  await fireEvent.click(within(form).getByRole('button', { name: 'Clear override' }));
  expect(sent.calls).toEqual([
    ['DELETE', '/devices/probe%3At1/properties/co2/override', undefined],
  ]);
});

async function overrideField(field: string, text: string): Promise<void> {
  const group = screen.getByRole('group', { name: field });
  await fireEvent.click(within(group).getByRole('checkbox', { name: 'Override' }));
  await fireEvent.input(within(group).getByRole('textbox', { name: field }), {
    target: { value: text },
  });
}

test('sends a number as a number, and other text in a number field as typed', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  await overrideField('Minimum', ' -10.5 ');
  await overrideField('Maximum', 'abc');
  await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  expect(sent.calls).toEqual([
    [
      'PUT',
      '/devices/probe%3At1/properties/temperature/override',
      { value_min: -10.5, value_max: 'abc' },
    ],
  ]);
});

test("shows the server's refusal and keeps the form open", async () => {
  sent.refuse = 'request validation failed';
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  await overrideField('Label', 'Soil');
  await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await tick();
  expect(screen.getByRole('alert').textContent).toBe('request validation failed');
  expect(screen.getByRole('form', { name: 'Override Temperature' })).toBeTruthy();
});

test.each([
  ['Save', 'Temperature'],
  ['Cancel', 'Temperature'],
  ['Clear override', 'co2'],
])('returns focus to Edit after %s', async (button, property) => {
  render(Properties, { device: device() });
  const edit = screen.getByRole('button', { name: `Edit ${property}` });
  await fireEvent.click(edit);
  await tick();
  expect(document.activeElement).toBe(
    screen.getByRole('heading', { name: `Override ${property}` }),
  );
  await fireEvent.click(screen.getByRole('button', { name: button }));
  await tick();
  expect(screen.queryByRole('form')).toBeNull();
  expect(document.activeElement).toBe(edit);
});

test("closes the form when the device leaves its transport's list", async () => {
  const { rerender } = render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  await rerender({ device: device({ in_catalog: false }) });
  expect(screen.queryByRole('form')).toBeNull();
});

test('keeps an edit in progress when the devices are read again', async () => {
  const { rerender } = render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperature' }));
  await overrideField('Label', 'Soil');
  await rerender({ device: device() });
  const label = screen.getByRole('group', { name: 'Label' });
  expect(within(label).getByRole('textbox', { name: 'Label' })).toHaveProperty('value', 'Soil');
});
