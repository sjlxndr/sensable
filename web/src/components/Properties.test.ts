// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The device page's Properties section (docs/specs/transports.md, criteria 37, 39 and 40).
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
      prop('co2', {
        source: 'inference',
        label: 'CO2',
        unit: 'ppm',
        override: { label: 'CO2', unit: 'ppm' },
        below: { label: null, unit: 'ppm_raw' },
      }),
      prop('dew_point', { source: 'derived', derived: true, unit: '°C' }),
      prop('relay', { label: 'Relay', type: 'binary', value_on: 1, value_off: false }),
      prop('mode', { label: 'Mode', type: 'enum', values: ['auto', 2] }),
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
  expect(within(row('CO2')).getByText('Override, over Inferred')).toBeTruthy();
  expect(within(row('dew_point')).getByText('Derived')).toBeTruthy();
  expect(screen.queryByRole('button', { name: /^Edit/ })).toBeNull();
});

test('offers an admin Edit on each property that is not derived', () => {
  render(Properties, { device: device() });
  expect(screen.getByRole('button', { name: 'Edit Temperature' })).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Edit CO2' })).toBeTruthy();
  expect(screen.queryByRole('button', { name: 'Edit dew_point' })).toBeNull();
});

test('names the Actions column for screen readers only', () => {
  render(Properties, { device: device() });
  // The test loads no app.css (main.ts imports it), so the class is checked here; the e2e checks size.
  const header = screen.getByRole('columnheader', { name: 'Actions' });
  expect(header.querySelector('.sr-only')?.textContent).toBe('Actions');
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
  await fireEvent.click(screen.getByRole('button', { name: 'Edit CO2' }));
  const form = screen.getByRole('form', { name: 'Override CO2' });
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
  ['Clear override', 'CO2'],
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

function field(name: string): HTMLElement {
  return screen.getByRole('group', { name });
}

async function tickOverride(name: string): Promise<HTMLElement> {
  const group = field(name);
  await fireEvent.click(within(group).getByRole('checkbox', { name: 'Override' }));
  return group;
}

async function save(): Promise<void> {
  await fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await tick();
}

const PUT = (prop: string, body: unknown) => [
  ['PUT', `/devices/probe%3At1/properties/${prop}/override`, body],
];

test('starts each value type from the JSON type of the value it opens with', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  const on = await tickOverride('On value');
  expect(within(on).getByRole('combobox', { name: 'On value type' })).toHaveProperty(
    'value',
    'number',
  );
  expect(within(on).getByRole('textbox', { name: 'On value' })).toHaveProperty('value', '1');
  const off = await tickOverride('Off value');
  expect(within(off).getByRole('combobox', { name: 'Off value type' })).toHaveProperty(
    'value',
    'boolean',
  );
  expect(within(off).getByRole('combobox', { name: 'Off value' })).toHaveProperty('value', 'false');
});

test('sends On and Off values as the type chosen for them', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  const on = await tickOverride('On value');
  await fireEvent.change(within(on).getByRole('combobox', { name: 'On value type' }), {
    target: { value: 'text' },
  });
  const off = await tickOverride('Off value');
  await fireEvent.change(within(off).getByRole('combobox', { name: 'Off value' }), {
    target: { value: 'true' },
  });
  await save();
  expect(sent.calls).toEqual(PUT('relay', { value_on: '1', value_off: true }));
});

test.each([
  ['true', 'true'],
  [' 1, 2 ', ' 1, 2 '],
  ['', null],
])('sends the Text On value %j as %j', async (typed, expected) => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  const on = await tickOverride('On value');
  await fireEvent.change(within(on).getByRole('combobox', { name: 'On value type' }), {
    target: { value: 'text' },
  });
  await fireEvent.input(within(on).getByRole('textbox', { name: 'On value' }), {
    target: { value: typed },
  });
  await save();
  expect(sent.calls).toEqual(PUT('relay', { value_on: expected }));
});

test('sends a Number On value read without its spaces, and an empty one as none', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  await overrideField('On value', ' 2 ');
  const off = await tickOverride('Off value');
  await fireEvent.change(within(off).getByRole('combobox', { name: 'Off value type' }), {
    target: { value: 'number' },
  });
  await fireEvent.input(within(off).getByRole('textbox', { name: 'Off value' }), {
    target: { value: '' },
  });
  await save();
  expect(sent.calls).toEqual(PUT('relay', { value_on: 2, value_off: null }));
});

test('refuses a Number that is not a finite number, and sends nothing', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  await overrideField('On value', 'abc');
  await save();
  expect(screen.getByRole('alert').textContent).toBe('On value: not a number.');
  expect(sent.calls).toEqual([]);
});

test('lists the values as entries, each with its type, and sends each as its type', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  const values = await tickOverride('Values');
  expect(within(values).getByRole('textbox', { name: 'Value 1' })).toHaveProperty('value', 'auto');
  expect(within(values).getByRole('combobox', { name: 'Value 1 type' })).toHaveProperty(
    'value',
    'text',
  );
  expect(within(values).getByRole('textbox', { name: 'Value 2' })).toHaveProperty('value', '2');
  expect(within(values).getByRole('combobox', { name: 'Value 2 type' })).toHaveProperty(
    'value',
    'number',
  );
  await fireEvent.input(within(values).getByRole('textbox', { name: 'Value 1' }), {
    target: { value: 'a,b' },
  });
  await fireEvent.click(within(values).getByRole('button', { name: 'Add value' }));
  await tick();
  const third = within(values).getByRole('textbox', { name: 'Value 3' });
  expect(document.activeElement).toBe(third);
  expect(within(values).getByRole('combobox', { name: 'Value 3 type' })).toHaveProperty(
    'value',
    'text',
  );
  await fireEvent.input(third, { target: { value: '1' } });
  await save();
  expect(sent.calls).toEqual(PUT('mode', { values: ['a,b', 2, '1'] }));
});

test('removes entries one at a time, and sends a list with none as none', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  const values = await tickOverride('Values');
  await fireEvent.click(within(values).getByRole('button', { name: 'Remove value 1' }));
  await tick();
  expect(document.activeElement).toBe(within(values).getByRole('button', { name: 'Add value' }));
  expect(within(values).getByRole('textbox', { name: 'Value 1' })).toHaveProperty('value', '2');
  await fireEvent.click(within(values).getByRole('button', { name: 'Remove value 1' }));
  expect(within(values).queryByRole('textbox')).toBeNull();
  await save();
  expect(sent.calls).toEqual(PUT('mode', { values: null }));
});

test('sends an empty Text entry as typed, and refuses an empty Number entry', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  const values = await tickOverride('Values');
  await fireEvent.input(within(values).getByRole('textbox', { name: 'Value 2' }), {
    target: { value: '' },
  });
  await save();
  expect(screen.getByRole('alert').textContent).toBe('Values: value 2 is not a number.');
  expect(sent.calls).toEqual([]);
  await fireEvent.change(within(values).getByRole('combobox', { name: 'Value 2 type' }), {
    target: { value: 'text' },
  });
  await save();
  expect(sent.calls).toEqual(PUT('mode', { values: ['auto', ''] }));
});

test('shows the inherited value of a field the stored override names', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit CO2' }));
  await tickOverride('Unit');
  expect(within(field('Unit')).getByText('From Inferred: ppm_raw')).toBeTruthy();
  await tickOverride('Label');
  expect(within(field('Label')).getByText('From Inferred')).toBeTruthy();
});

test('switching a value to True/false starts it at true when its text is neither', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  const on = await tickOverride('On value');
  await fireEvent.change(within(on).getByRole('combobox', { name: 'On value type' }), {
    target: { value: 'boolean' },
  });
  expect(within(on).getByRole('combobox', { name: 'On value' })).toHaveProperty('value', 'true');
  await save();
  expect(sent.calls).toEqual(PUT('relay', { value_on: true }));
});

test('keeps the entries in progress when the devices are read again', async () => {
  const { rerender } = render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  const values = await tickOverride('Values');
  await fireEvent.click(within(values).getByRole('button', { name: 'Add value' }));
  await fireEvent.input(within(values).getByRole('textbox', { name: 'Value 3' }), {
    target: { value: 'x' },
  });
  await rerender({ device: device() });
  expect(within(field('Values')).getByRole('textbox', { name: 'Value 3' })).toHaveProperty(
    'value',
    'x',
  );
});

test('opens a second edit with its own values, and its focus still lands', async () => {
  render(Properties, { device: device() });
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  await tickOverride('Values');
  await fireEvent.click(screen.getByRole('button', { name: 'Remove value 1' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Relay' }));
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Mode' }));
  const values = await tickOverride('Values');
  expect(within(values).getByRole('textbox', { name: 'Value 1' })).toHaveProperty('value', 'auto');
  await fireEvent.click(within(values).getByRole('button', { name: 'Remove value 1' }));
  await tick();
  expect(document.activeElement).toBe(within(values).getByRole('button', { name: 'Add value' }));
});
