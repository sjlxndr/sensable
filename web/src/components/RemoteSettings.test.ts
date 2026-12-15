// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/remote-settings.md, Behavior 8 and acceptance criterion 5.
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import type { RemoteRequest, RemoteSetting } from '../lib/remote';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Property, Site } from '../lib/types';
import RemoteSettings from './RemoteSettings.svelte';

const api = vi.hoisted(() => ({
  list: [] as unknown[],
  sent: [] as { method: string; path: string; body: unknown }[],
  fail: null as Error | null,
  answer: null as unknown,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => Promise.resolve(api.list),
  send: (method: string, path: string, body?: unknown) => {
    api.sent.push({ method, path, body });
    return api.fail ? Promise.reject(api.fail) : Promise.resolve(api.answer);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));
const NOW = Date.parse('2026-12-06T12:00:00Z');

function setting(over: Partial<RemoteSetting>): RemoteSetting {
  return {
    key: 'k',
    label: 'K',
    type: 'number',
    min: null,
    max: null,
    step: null,
    unit: null,
    choices: null,
    description: null,
    value: null,
    request: null,
    ...over,
  };
}

const UNITS = setting({
  key: 'temperature_units',
  label: 'Temperature units',
  type: 'choice',
  choices: ['celsius', 'fahrenheit'],
  value: 'celsius',
});
const CAL = setting({
  key: 'temperature_calibration',
  label: 'Temperature calibration',
  min: -50,
  max: 50,
  step: 0.1,
  unit: '°C',
  value: 0,
});
const LOCK = setting({ key: 'child_lock', label: 'Child lock', type: 'boolean', value: false });

function req(over: Partial<RemoteRequest> = {}): RemoteRequest {
  return {
    id: 'r1',
    device: 'a',
    key: 'temperature_units',
    value: 'fahrenheit',
    status: 'pending',
    sends: 1,
    made_at: '2026-12-06T11:59:50Z',
    ended_at: null,
    ...over,
  };
}

function prop(property: string, over: Partial<Property> = {}): Property {
  return {
    property,
    source: 'self-description',
    type: 'enum',
    name: property,
    access: 7,
    writable: true,
    diagnostic: false,
    derived: false,
    category: 'config',
    ...over,
  };
}

function device(): Device {
  return {
    id: 'a',
    friendly_name: 'a',
    label: 'Sensor',
    properties: [
      prop('temperature_units'),
      prop('temperature_calibration', { type: 'numeric' }),
      prop('child_lock', { type: 'binary', value_on: 'LOCK', value_off: 'UNLOCK' }),
    ],
    state: {},
  } as unknown as Device;
}

function site(control: boolean): Site {
  return { features: { control }, app_name: 'Sensable' } as unknown as Site;
}

beforeEach(() => {
  api.list = [UNITS, CAL, LOCK];
  api.sent = [];
  api.fail = null;
  api.answer = null;
  app.me = testMe(['operator']);
  app.site = site(true);
  app.remoteRequests = {};
  app.now = NOW;
});

async function show(): Promise<HTMLElement> {
  render(RemoteSettings, { device: device() });
  await settle();
  return screen.getByRole('region', { name: 'Settings on the device' });
}

test('an operator with control on gets a labeled control per setting', async () => {
  const section = await show();
  const units = within(section).getByRole('combobox', { name: 'Temperature units' });
  expect((units as HTMLSelectElement).value).toBe('celsius');
  const cal = within(section).getByRole('spinbutton', { name: 'Temperature calibration (°C)' });
  expect(cal.getAttribute('min')).toBe('-50');
  expect(cal.getAttribute('step')).toBe('0.1');
  expect(within(section).getByRole('checkbox', { name: 'Child lock' })).toBeTruthy();
  expect(within(section).getAllByRole('button', { name: 'Save' })).toHaveLength(3);
});

test('save sends the value, keeps focus on Save, and announces the request', async () => {
  const section = await show();
  const units = within(section).getByRole('combobox', { name: 'Temperature units' });
  await fireEvent.change(units, { target: { value: 'fahrenheit' } });
  api.answer = req();
  const save = within(section).getAllByRole('button', { name: 'Save' })[0]!;
  save.focus();
  await fireEvent.click(save);
  await settle();
  expect(api.sent).toEqual([
    {
      method: 'PUT',
      path: '/devices/a/remote-settings/temperature_units',
      body: { value: 'fahrenheit' },
    },
  ]);
  expect(document.activeElement).toBe(save);
  const status = units.closest('form')!.querySelector('[role="status"]')!;
  expect(status.textContent).toContain('Waiting for the device');
  // An event for the request ending moves the line on.
  app.remoteRequests['a temperature_units'] = req({
    status: 'applied',
    ended_at: '2026-12-06T11:59:58Z',
  });
  await settle();
  expect(status.textContent).toContain('Applied');
});

test('a read of the device list keeps a choice not yet saved (#230)', async () => {
  // The device list's reads (the stream's first open, a catalog or site event) give the page a
  // new copy of the same device.
  const { rerender } = render(RemoteSettings, { device: device() });
  await settle();
  const section = screen.getByRole('region', { name: 'Settings on the device' });
  const units = within(section).getByRole('combobox', { name: 'Temperature units' });
  await fireEvent.change(units, { target: { value: 'fahrenheit' } });
  await rerender({ device: device() });
  await settle();
  api.answer = req();
  await fireEvent.submit(units.closest('form')!);
  await settle();
  expect(api.sent[0]!.body).toEqual({ value: 'fahrenheit' });
});

test('while a save runs, its Save button stays focusable rather than disabled', async () => {
  // A disabled button drops focus in browsers, which jsdom does not model.
  const section = await show();
  api.answer = new Promise(() => {});
  const save = within(section).getAllByRole('button', { name: 'Save' })[0]!;
  save.focus();
  await fireEvent.click(save);
  expect(save.hasAttribute('disabled')).toBe(false);
  expect(save.getAttribute('aria-disabled')).toBe('true');
  await fireEvent.click(save);
  expect(api.sent).toHaveLength(1);
});

test('a boolean is sent as true or false', async () => {
  const section = await show();
  await fireEvent.click(within(section).getByRole('checkbox', { name: 'Child lock' }));
  api.answer = req({ key: 'child_lock', value: true });
  const forms = section.querySelectorAll('form');
  await fireEvent.submit(forms[2]!);
  await settle();
  expect(api.sent[0]!.body).toEqual({ value: true });
});

test('a refusal is shown as an alert tied to the control', async () => {
  const section = await show();
  api.fail = new ApiError(422, 'value out of range [-50, 50]');
  const cal = within(section).getByRole('spinbutton', { name: 'Temperature calibration (°C)' });
  await fireEvent.input(cal, { target: { value: '60' } });
  await fireEvent.submit(cal.closest('form')!);
  await settle();
  const alert = screen.getByRole('alert');
  expect(alert.textContent).toContain('out of range');
  expect(cal.getAttribute('aria-describedby')).toContain(alert.id);
});

test('the request read with the list is shown', async () => {
  const ended = '2026-12-06T10:00:00Z';
  api.list = [{ ...UNITS, request: req({ status: 'not_confirmed', ended_at: ended }) }];
  const section = await show();
  expect(within(section).getByRole('status').textContent).toContain('Not confirmed');
});

test.each([
  ['a viewer', ['viewer'], true],
  ['an operator with control off', ['operator'], false],
])('%s sees the values read-only', async (_, roles, control) => {
  app.me = testMe(roles as ('viewer' | 'operator')[]);
  app.site = site(control);
  const section = await show();
  expect(within(section).queryByRole('button')).toBeNull();
  expect(within(section).queryByRole('combobox')).toBeNull();
  expect(section.textContent).toContain('Temperature units');
  expect(section.textContent).toContain('celsius');
  expect(section.textContent).toContain('0 °C');
  expect(section.textContent).toContain('Off');
});

test('no settings, no section', async () => {
  api.list = [];
  render(RemoteSettings, { device: device() });
  await settle();
  expect(screen.queryByRole('region', { name: 'Settings on the device' })).toBeNull();
});

test('a choice of numbers is sent as the number', async () => {
  api.list = [
    setting({ key: 'mode', label: 'Mode', type: 'choice', choices: [1, 2, 3], value: 1 }),
  ];
  const section = await show();
  const mode = within(section).getByRole('combobox', { name: 'Mode' });
  await fireEvent.change(mode, { target: { value: '2' } });
  api.answer = req({ key: 'mode', value: 2 });
  await fireEvent.submit(mode.closest('form')!);
  await settle();
  expect(api.sent[0]!.body).toEqual({ value: 2 });
});

test('the list is read again when the stream reconnects', async () => {
  const section = await show();
  expect(within(section).queryByRole('combobox', { name: 'Mode' })).toBeNull();
  api.list = [setting({ key: 'mode', label: 'Mode', type: 'choice', choices: ['a'], value: 'a' })];
  app.resyncs++;
  await settle();
  expect(screen.getByRole('combobox', { name: 'Mode' })).toBeTruthy();
});
