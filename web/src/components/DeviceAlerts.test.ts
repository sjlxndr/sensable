// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type {
  AlertLevel,
  Device,
  DeviceAlertRule,
  DeviceAlerts,
  Severity,
  Site,
} from '../lib/types';
import DeviceAlertsSection from './DeviceAlerts.svelte';

const calls = vi.hoisted(() => ({
  get: vi.fn<(path: string) => Promise<unknown>>(),
  send: vi.fn<(method: string, path: string, body?: unknown) => Promise<unknown>>(),
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: calls.get,
  send: calls.send,
}));

const settle = () => new Promise((done) => setTimeout(done));

const levels = (
  info: number | null,
  warning: number | null,
  critical: number | null,
): Record<Severity, AlertLevel> => ({
  info: { on: info !== null, value: info },
  warning: { on: warning !== null, value: warning },
  critical: { on: critical !== null, value: critical },
});

const builtin = (
  id: string,
  name: string,
  kind: DeviceAlertRule['kind'],
  site: Partial<DeviceAlertRule['site']>,
): DeviceAlertRule => ({
  id,
  name,
  kind,
  property: null,
  direction: null,
  applies: true,
  site: { on: true, severity: 'warning', percent: null, after: null, levels: null, ...site },
  override: null,
});

const heat: DeviceAlertRule = {
  id: 'greenhouse-heat',
  name: 'Greenhouse heat',
  kind: 'threshold',
  property: 'temperature',
  direction: 'above',
  applies: true,
  site: { on: true, severity: null, percent: null, after: null, levels: levels(null, 30, 35) },
  override: null,
};

const stored = (over: Partial<DeviceAlerts> = {}): DeviceAlerts => ({
  off: false,
  rules: [
    builtin('offline', 'Device offline', 'offline', {}),
    builtin('stale', 'No recent data', 'stale', { after: '2h' }),
    builtin('battery-low', 'Battery low', 'battery', { severity: 'info', percent: 20 }),
    heat,
  ],
  ...over,
});

const sensor = {
  id: '0xsensor',
  label: 'Greenhouse sensor',
  in_catalog: true,
} as unknown as Device;

const group = (name: string) => screen.getByRole('group', { name });
const own = (name: string) =>
  within(group(name)).getByLabelText('Own setting for this device') as HTMLInputElement;

let answer: DeviceAlerts;

beforeEach(() => {
  answer = stored();
  calls.get.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  calls.send.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  app.site = { alerts_source: 'database' } as unknown as Site;
});

async function shown(): Promise<void> {
  render(DeviceAlertsSection, { device: sensor });
  await settle();
}

test('each rule that applies shows the site line', async () => {
  answer.rules[0]!.site.on = false;
  await shown();
  expect(calls.get).toHaveBeenCalledWith('/devices/0xsensor/alerts');
  expect(within(group('Device offline')).getByText('Site: off, warning')).toBeTruthy();
  expect(within(group('No recent data')).getByText('Site: on, warning, after 2h')).toBeTruthy();
  expect(within(group('Battery low')).getByText('Site: on, info, below 20%')).toBeTruthy();
  expect(
    within(group('Greenhouse heat')).getByText('Site: warning above 30, critical above 35'),
  ).toBeTruthy();
});

// docs/specs/automation-not-followed.md, Behavior 11.
test('the not-followed alert shows as on/off with a severity, and saves those', async () => {
  const id = 'automation-not-followed';
  answer.rules.splice(3, 0, builtin(id, 'Device not following its automation', 'automation', {}));
  await shown();
  const name = 'Device not following its automation';
  expect(within(group(name)).getByText('Site: on, warning')).toBeTruthy();
  await fireEvent.click(own(name));
  const g = within(group(name));
  expect(g.queryByLabelText(/percent/i)).toBeNull();
  expect(g.queryByLabelText(/after/i)).toBeNull();
  await fireEvent.click(g.getByLabelText('On'));
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', `/devices/0xsensor/alerts/${id}`, {
    on: false,
    severity: null,
    percent: null,
    levels: null,
  });
});

test('turning the device off saves at once and is announced', async () => {
  await shown();
  const box = screen.getByLabelText('Raise alerts for this device') as HTMLInputElement;
  expect(box.checked).toBe(true);
  answer = stored({ off: true });
  await fireEvent.click(box);
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/devices/0xsensor/alerts', { off: true });
  expect(screen.getByRole('status').textContent).toBe('Alerts are off for Greenhouse sensor.');
  expect(group('Greenhouse heat')).toBeTruthy(); // the groups stay
});

test("a built-in's own setting is saved", async () => {
  await shown();
  await fireEvent.click(own('Device offline'));
  const g = within(group('Device offline'));
  await fireEvent.click(g.getByLabelText('On'));
  await fireEvent.change(g.getByLabelText('Severity'), { target: { value: 'critical' } });
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/devices/0xsensor/alerts/offline', {
    on: false,
    severity: 'critical',
    percent: null,
    levels: null,
  });
  expect(screen.getByRole('status').textContent).toBe('Saved Device offline.');
});

test("battery low's own percent is saved", async () => {
  await shown();
  await fireEvent.click(own('Battery low'));
  const g = within(group('Battery low'));
  expect(g.queryByLabelText('Percent')).toBeTruthy();
  await fireEvent.input(g.getByLabelText('Percent'), { target: { value: '40' } });
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/devices/0xsensor/alerts/battery-low', {
    on: true,
    severity: null,
    percent: 40,
    levels: null,
  });
});

test("a rule's own levels start from the site's and are saved", async () => {
  await shown();
  await fireEvent.click(own('Greenhouse heat'));
  const g = within(group('Greenhouse heat'));
  expect(g.queryByLabelText('Severity')).toBeNull();
  expect((g.getByLabelText('Warning value') as HTMLInputElement).value).toBe('30');
  await fireEvent.input(g.getByLabelText('Warning value'), { target: { value: '40' } });
  await fireEvent.click(g.getByLabelText('Critical'));
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/devices/0xsensor/alerts/greenhouse-heat', {
    on: true,
    severity: null,
    percent: null,
    levels: { ...levels(null, 40, null), critical: { on: false, value: 35 } },
  });
});

test('unchecking own setting and saving removes it', async () => {
  answer.rules[3] = {
    ...heat,
    override: { on: false, severity: null, percent: null, levels: null },
  };
  await shown();
  expect(own('Greenhouse heat').checked).toBe(true);
  await fireEvent.click(own('Greenhouse heat'));
  calls.send.mockResolvedValueOnce(undefined);
  await fireEvent.click(within(group('Greenhouse heat')).getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('DELETE', '/devices/0xsensor/alerts/greenhouse-heat');
  expect(screen.getByRole('status').textContent).toBe("Greenhouse heat uses the site's setting.");
});

test('rules that no longer match are listed with Remove', async () => {
  answer.rules.push({
    ...heat,
    id: 'porch-heat',
    name: 'Porch heat',
    applies: false,
    override: { on: false, severity: null, percent: null, levels: null },
  });
  await shown();
  const list = screen.getByRole('list', { name: 'Rules that no longer match' });
  expect(within(list).getByText('Porch heat')).toBeTruthy();
  expect(screen.queryByRole('group', { name: 'Porch heat' })).toBeNull();
  calls.send.mockResolvedValueOnce(undefined);
  await fireEvent.click(within(list).getByRole('button', { name: 'Remove Porch heat' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('DELETE', '/devices/0xsensor/alerts/porch-heat');
});

test('a refused save keeps what was typed and shows the reason', async () => {
  await shown();
  await fireEvent.click(own('Greenhouse heat'));
  const g = within(group('Greenhouse heat'));
  await fireEvent.input(g.getByLabelText('Warning value'), { target: { value: '50' } });
  calls.send.mockRejectedValueOnce(
    new ApiError(422, 'levels: the levels that are on must rise from info to critical'),
  );
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(g.getByRole('alert').textContent).toContain('must rise');
  expect(document.activeElement).toBe(g.getByRole('button', { name: 'Save' }));
  expect((g.getByLabelText('Warning value') as HTMLInputElement).value).toBe('50');
  expect(own('Greenhouse heat').checked).toBe(true);
});

test('a reload on the site event keeps an unsaved edit', async () => {
  await shown();
  await fireEvent.click(own('Greenhouse heat'));
  await fireEvent.input(within(group('Greenhouse heat')).getByLabelText('Warning value'), {
    target: { value: '33' },
  });
  answer.rules[0]!.site.on = false;
  app.site = { alerts_source: 'database' } as unknown as Site;
  await settle();
  expect(calls.get).toHaveBeenCalledTimes(2);
  expect(within(group('Device offline')).getByText('Site: off, warning')).toBeTruthy();
  const g = within(group('Greenhouse heat'));
  expect((g.getByLabelText('Warning value') as HTMLInputElement).value).toBe('33');
});

test("an own setting that leaves a rule's levels as the site's sends none", async () => {
  await shown();
  await fireEvent.click(own('Greenhouse heat'));
  const g = within(group('Greenhouse heat'));
  await fireEvent.click(g.getByLabelText('On'));
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/devices/0xsensor/alerts/greenhouse-heat', {
    on: false,
    severity: null,
    percent: null,
    levels: null,
  });
});

test("an own setting that leaves battery low's percent as the site's sends none", async () => {
  await shown();
  await fireEvent.click(own('Battery low'));
  const g = within(group('Battery low'));
  await fireEvent.change(g.getByLabelText('Severity'), { target: { value: 'warning' } });
  await fireEvent.click(g.getByRole('button', { name: 'Save' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/devices/0xsensor/alerts/battery-low', {
    on: true,
    severity: 'warning',
    percent: null,
    levels: null,
  });
});

test('a refused alerts-off shows the reason and keeps the box as it was', async () => {
  await shown();
  const box = screen.getByLabelText('Raise alerts for this device') as HTMLInputElement;
  calls.send.mockRejectedValueOnce(new ApiError(409, 'alerts are managed in the file'));
  await fireEvent.click(box);
  await settle();
  expect(screen.getByRole('alert').textContent).toContain('managed in the file');
  expect(box.checked).toBe(true);
  expect(document.activeElement).toBe(box);
});

test('focus returns to the control after each action, and to the heading after the last Remove', async () => {
  answer.rules.push({
    ...heat,
    id: 'porch-heat',
    name: 'Porch heat',
    applies: false,
    override: { on: false, severity: null, percent: null, levels: null },
  });
  const porch = answer.rules.at(-1)!;
  answer.rules.push({ ...porch, id: 'shed-heat', name: 'Shed heat' });
  answer.rules.push({ ...porch, id: 'barn-heat', name: 'Barn heat' });
  await shown();
  const box = screen.getByLabelText('Raise alerts for this device');
  await fireEvent.click(box);
  await settle();
  expect(document.activeElement).toBe(box);
  const save = within(group('Device offline')).getByRole('button', { name: 'Save' });
  await fireEvent.click(own('Device offline'));
  answer.rules[0]!.override = { on: true, severity: null, percent: null, levels: null };
  await fireEvent.click(save);
  await settle();
  expect(document.activeElement).toBe(save);
  await fireEvent.click(own('Device offline'));
  answer.rules[0]!.override = null;
  calls.send.mockResolvedValueOnce(undefined);
  await fireEvent.click(save);
  await settle();
  expect(document.activeElement).toBe(own('Device offline'));
  answer.rules[0]!.override = { on: true, severity: null, percent: null, levels: null };
  app.site = { alerts_source: 'database' } as unknown as Site;
  await settle();
  await fireEvent.click(own('Device offline'));
  calls.send.mockRejectedValueOnce(new ApiError(409, 'refused'));
  await fireEvent.click(save);
  await settle();
  expect(document.activeElement).toBe(save); // a refused removal leaves Save enabled
  const removing = async (name: string, id: string) => {
    answer.rules = answer.rules.filter((r) => r.id !== id);
    calls.send.mockResolvedValueOnce(undefined);
    await fireEvent.click(screen.getByRole('button', { name: `Remove ${name}` }));
    await settle();
  };
  await removing('Shed heat', 'shed-heat');
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Remove Barn heat' }));
  await removing('Barn heat', 'barn-heat');
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Remove Porch heat' }));
  await removing('Porch heat', 'porch-heat');
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Alerts' }));
});

// docs/specs/alerts-unplaced-devices.md, Behavior 4.
const NO_LOCATION = 'No alerts until it has a location.';

test.each([
  ['an unplaced device with locations in Sensable', null, 'database', true, true],
  ['a placed device', { id: 'greenhouse', name: 'Greenhouse' }, 'database', true, false],
  ['an unplaced device with locations in the file', null, 'config', true, false],
  ['an unplaced device Zigbee2MQTT does not list', null, 'database', false, false],
])('the no-location line for %s', async (_, location, source, in_catalog, shows) => {
  app.site = { alerts_source: 'database', locations_source: source } as unknown as Site;
  render(DeviceAlertsSection, { device: { ...sensor, location, in_catalog } as Device });
  await settle();
  expect(screen.queryByText(NO_LOCATION) !== null).toBe(shows);
  expect(screen.getByLabelText('Raise alerts for this device')).toBeTruthy();
});
