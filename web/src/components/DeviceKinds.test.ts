// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The Admin page's Device kinds section (docs/specs/designation-kinds.md, Behavior 18).
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import type { DesignationType } from '../designations/kind';
import { app } from '../lib/state.svelte';
import type { DeviceKind, Site } from '../lib/types';
import { probeKinded, probeType, probeTypeOther } from '../testing/probes';
import DeviceKinds from './DeviceKinds.svelte';

const types = vi.hoisted(() => ({}) as Record<string, DesignationType>);
vi.mock('../designations/registry', () => ({ DESIGNATION_TYPES: types }));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
const refusals = vi.hoisted(() => [] as Error[]);
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    const refused = refusals.shift();
    return refused ? Promise.reject(refused) : Promise.resolve({});
  },
}));

const KINDS: DeviceKind[] = [
  { id: 'fan', name: 'Fan', used_by: 2 },
  { id: 'light', name: 'Light', used_by: 0 },
];
const settle = () => new Promise((done) => setTimeout(done));
const section = () => within(screen.getByRole('region', { name: 'Device kinds' }));
const item = (name: string) =>
  section()
    .getByRole('button', { name: `Rename ${name}` })
    .closest('li') as HTMLLIElement;
const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ').trim();

beforeEach(() => {
  sent.length = 0;
  refusals.length = 0;
  for (const k of Object.keys(types)) delete types[k];
  types.probe_type = probeType;
  types.probe_type_other = probeTypeOther;
  types.probe_kinded = probeKinded;
  app.site = { device_settings_source: 'database' } as unknown as Site;
  app.kinds = KINDS;
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

afterEach(() => {
  app.site = null;
  app.kinds = [];
});

test('is absent while device settings come from the config file', () => {
  app.site = { device_settings_source: 'config' } as unknown as Site;
  render(DeviceKinds);
  expect(screen.queryByRole('region', { name: 'Device kinds' })).toBeNull();
});

test('names the built-in types, which are the installed types that are not kinded', () => {
  render(DeviceKinds);
  expect(section().getByText('Built in: Probe type, Other probe type.')).toBeTruthy();
});

test('omits the built-in line while every installed type is kinded', () => {
  delete types.probe_type;
  delete types.probe_type_other;
  render(DeviceKinds);
  expect(section().queryByText(/^Built in/)).toBeNull();
});

test('lists each kind with how many devices use it', () => {
  render(DeviceKinds);
  expect(text(item('Fan').children[0]!)).toBe('Fan Used by 2 devices');
  expect(text(item('Light').children[0]!)).toBe('Light Used by no devices');
});

test('Remove is disabled while a kind is in use, with the reason', () => {
  render(DeviceKinds);
  const fan = section().getByRole('button', { name: 'Remove Fan' }) as HTMLButtonElement;
  expect(fan.disabled).toBe(true);
  expect(fan.getAttribute('aria-describedby')).toBe('kind-use-fan');
  expect(document.getElementById('kind-use-fan')!.textContent).toBe('Used by 2 devices');
  expect(
    (section().getByRole('button', { name: 'Remove Light' }) as HTMLButtonElement).disabled,
  ).toBe(false);
});

test('adds a kind and announces it', async () => {
  render(DeviceKinds);
  await fireEvent.input(section().getByLabelText('New kind'), { target: { value: 'Pump' } });
  await fireEvent.click(section().getByRole('button', { name: 'Add a kind' }));
  await settle();
  expect(sent.at(-1)).toEqual({ method: 'POST', path: '/device-kinds', body: { name: 'Pump' } });
  expect(app.reloadSite).toHaveBeenCalled();
  expect(section().getByRole('status').textContent).toBe('Kind added.');
  expect((section().getByLabelText('New kind') as HTMLInputElement).value).toBe('');
});

test('renames a kind and announces it', async () => {
  render(DeviceKinds);
  await fireEvent.click(section().getByRole('button', { name: 'Rename Light' }));
  const name = section().getByLabelText('Name') as HTMLInputElement;
  expect(name.value).toBe('Light');
  await fireEvent.input(name, { target: { value: 'Lamp' } });
  await fireEvent.click(section().getByRole('button', { name: 'Save' }));
  await settle();
  expect(sent.at(-1)).toEqual({
    method: 'PATCH',
    path: '/device-kinds/light',
    body: { name: 'Lamp' },
  });
  expect(section().getByRole('status').textContent).toBe('Kind renamed.');
});

test('removes a kind and announces it', async () => {
  render(DeviceKinds);
  await fireEvent.click(section().getByRole('button', { name: 'Remove Light' }));
  await settle();
  expect(sent.at(-1)).toEqual({ method: 'DELETE', path: '/device-kinds/light', body: undefined });
  expect(section().getByRole('status').textContent).toBe('Kind removed.');
});

describe('a refusal', () => {
  test('shows in the alert banner and keeps the name typed', async () => {
    refusals.push(new Error('a kind named Fan exists'));
    render(DeviceKinds);
    await fireEvent.input(section().getByLabelText('New kind'), { target: { value: 'fan' } });
    await fireEvent.click(section().getByRole('button', { name: 'Add a kind' }));
    await settle();
    expect(section().getByRole('alert').textContent).toContain('a kind named Fan exists');
    expect((section().getByLabelText('New kind') as HTMLInputElement).value).toBe('fan');
    expect(section().getByRole('status').textContent).toBe('');
  });
});
