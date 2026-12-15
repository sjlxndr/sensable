// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type {
  AlertRuleConfig,
  AlertsConfig,
  AlertSettings,
  AlertsImport,
  Device,
  NotFollowed,
  Site,
} from '../lib/types';
import AlertsAdmin from './AlertsAdmin.svelte';

const api = vi.hoisted(() => ({
  gets: {} as Record<string, unknown>,
  sent: [] as { method: string; path: string; body: unknown }[],
  fail: null as Error | null,
  answer: null as unknown,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) =>
    api.gets[path] instanceof Error
      ? Promise.reject(api.gets[path])
      : Promise.resolve(structuredClone(api.gets[path])),
  send: (method: string, path: string, body?: unknown) => {
    api.sent.push({ method, path, body });
    return api.fail ? Promise.reject(api.fail) : Promise.resolve(api.answer);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));
const GH = '0xa4c1380000000001';

const SETTINGS: AlertSettings = {
  offline: { on: true, severity: 'warning' },
  stale: { on: true, severity: 'warning', after: '2h' },
  battery_low: { on: true, severity: 'info', percent: 20, hysteresis: 5, repeat: '1d' },
  firmware_update: { on: false, severity: 'info' },
  repeat: null,
  max_notifications_per_hour: 30,
};
const NOT_FOLLOWED: NotFollowed = { on: true, severity: 'warning', after: '10m' };

const RULE: AlertRuleConfig = {
  id: 'greenhouse-heat',
  name: 'Greenhouse heat',
  device: GH,
  location: 'greenhouse',
  property: 'temperature',
  direction: 'above',
  levels: {
    info: { on: true, value: 25 },
    warning: { on: false, value: null },
    critical: { on: true, value: 35 },
  },
  hysteresis: 1,
  hold: '0s',
  repeat: null,
  device_found: true,
};

const config = (over: Partial<AlertsConfig> = {}): AlertsConfig => ({
  source: 'database',
  settings: structuredClone(SETTINGS),
  not_followed: structuredClone(NOT_FOLLOWED),
  rules: [structuredClone(RULE)],
  ...over,
});

const site = (source: 'config' | 'database'): Site =>
  ({
    alerts_source: source,
    timezone: 'UTC',
    locations: [{ id: 'greenhouse', name: 'Greenhouse', parent: null }],
  }) as unknown as Site;

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  };
  api.gets = { '/alerts/settings': config() };
  api.sent = [];
  api.fail = null;
  api.answer = null;
  app.me = null;
  app.devices = {
    [GH]: {
      id: GH,
      friendly_name: 'greenhouse_th',
      label: 'Greenhouse sensor',
      properties: [{ property: 'temperature', type: 'numeric' }],
    } as unknown as Device,
  };
  app.reloadSite = vi.fn(() => Promise.resolve());
});

const dialog = (name: string) =>
  [...document.querySelectorAll('dialog')].find((d) => d.textContent!.includes(name))!;
const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ');
const field = (name: string) => screen.getByLabelText(name) as HTMLInputElement;

async function managed(): Promise<void> {
  app.site = site('database');
  render(AlertsAdmin);
  await settle();
}

test('before the switch it offers the switch, listing what it copies and changes', async () => {
  app.site = site('config');
  const preview: AlertsImport = {
    settings: SETTINGS,
    rules: [{ ...RULE, device: 'lost_sensor' }],
    unresolved: ['greenhouse-heat'],
    adjusted: [{ rule: null, field: 'max_notifications_per_hour', value: 1000 }],
    dropped: [{ rule: 'endless', reason: 'its above is not finite' }],
  };
  api.gets['/alerts/import'] = preview;
  render(AlertsAdmin);
  expect(screen.queryByRole('checkbox')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Manage alerts in Sensable' }));
  await settle();
  const d = dialog('This copies these settings and rules');
  expect(d.open).toBe(true);
  const t = text(d);
  expect(t).toContain('Device offline: on, warning');
  expect(t).toContain('Rule Greenhouse heat: lost_sensor, while in Greenhouse: temperature above');
  expect(t).toContain('(info 25, critical 35)');
  expect(t).toContain('match nothing until edited: greenhouse-heat');
  expect(t).toContain('Setting max_notifications_per_hour: 1000');
  expect(t).toContain('endless: its above is not finite');
  expect(t).toContain('This is one-way');
  await fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
  await settle();
  expect(api.sent).toEqual([{ method: 'POST', path: '/alerts/import', body: undefined }]);
  expect(app.reloadSite).toHaveBeenCalled();
  expect(screen.getByRole('status').textContent).toContain('managed in Sensable now');
});

test('after the switch, the built-ins, the settings and the rules show as controls', async () => {
  await managed();
  const offline = within(screen.getByRole('group', { name: 'Device offline' }));
  expect((offline.getByRole('checkbox', { name: 'On' }) as HTMLInputElement).checked).toBe(true);
  expect((offline.getByLabelText('Severity') as HTMLSelectElement).value).toBe('warning');
  expect(field('Default stale-after').value).toBe('2h');
  expect(field('Below percent').value).toBe('20');
  expect(field('Push notifications per hour, at most').value).toBe('30');
  const rules = screen.getByRole('list');
  expect(text(rules)).toContain('Greenhouse heat');
  expect(text(rules)).toContain(
    'Greenhouse sensor, while in Greenhouse: temperature above (info 25, critical 35)',
  );
  expect(screen.queryByText(/config\/sensable\.yaml/)).toBeNull();
});

test('saving the settings sends them and shows them once the server confirms', async () => {
  await managed();
  const stale = within(screen.getByRole('group', { name: 'No recent data' }));
  await fireEvent.click(stale.getByRole('checkbox', { name: 'On' }));
  await fireEvent.change(stale.getByLabelText('Severity'), { target: { value: 'critical' } });
  await fireEvent.input(field('Default stale-after'), { target: { value: '' } });
  await fireEvent.input(field('Default repeat'), { target: { value: '4h' } });
  const saved = { ...SETTINGS, stale: { on: false, severity: 'critical', after: null } };
  api.answer = config({ settings: { ...saved, repeat: '4h' } as AlertSettings });
  await fireEvent.click(screen.getByRole('button', { name: 'Save alert settings' }));
  await settle();
  expect(api.sent).toEqual([
    {
      method: 'PATCH',
      path: '/alerts/settings',
      body: { ...saved, repeat: '4h', not_followed: NOT_FOLLOWED },
    },
  ]);
  expect(screen.getByRole('status').textContent).toBe('Alert settings saved.');
});

test('a refused settings save says why and keeps what was typed', async () => {
  await managed();
  api.fail = new ApiError(422, 'stale.after: must be from 1 minute to 365 days');
  await fireEvent.input(field('Default stale-after'), { target: { value: '5s' } });
  await fireEvent.click(screen.getByRole('button', { name: 'Save alert settings' }));
  await settle();
  expect(screen.getByRole('alert').textContent).toBe(
    'Not saved: stale.after: must be from 1 minute to 365 days',
  );
  expect(field('Default stale-after').value).toBe('5s');
  expect(screen.getByRole('status').textContent).toBe('');
});

test('adding a rule sends the form and lists it once the server has it', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Add rule' }));
  const form = within(screen.getByRole('form', { name: 'Add rule' }));
  await fireEvent.input(form.getByLabelText('Name'), { target: { value: 'Too dry' } });
  await fireEvent.change(form.getByLabelText('Device'), { target: { value: GH } });
  await fireEvent.input(form.getByLabelText('Property'), { target: { value: 'humidity' } });
  await fireEvent.change(form.getByLabelText('Alert when the value is'), {
    target: { value: 'below' },
  });
  await fireEvent.input(form.getByLabelText('Warning value'), { target: { value: '30' } });
  await fireEvent.click(form.getByRole('checkbox', { name: 'Critical' }));
  await fireEvent.input(form.getByLabelText('Critical value'), { target: { value: '20' } });
  await fireEvent.input(form.getByLabelText('For'), { target: { value: '10m' } });
  const added = { ...RULE, id: 'too-dry', name: 'Too dry' };
  api.gets['/alerts/settings'] = config({ rules: [RULE, added] });
  await fireEvent.click(form.getByRole('button', { name: 'Save rule' }));
  await settle();
  expect(api.sent).toEqual([
    {
      method: 'POST',
      path: '/alert-rules',
      body: {
        name: 'Too dry',
        location: null,
        device: GH,
        property: 'humidity',
        direction: 'below',
        levels: {
          info: { on: false, value: null },
          warning: { on: true, value: 30 },
          critical: { on: true, value: 20 },
        },
        hysteresis: 0,
        hold: '10m',
        repeat: null,
      },
    },
  ]);
  expect(screen.queryByRole('form')).toBeNull();
  expect(screen.getByRole('button', { name: 'Edit Too dry' })).toBeTruthy();
  expect(screen.getByRole('status').textContent).toBe('Rule Too dry saved.');
});

test('a refused rule save says why next to the form and keeps it as typed', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
  const form = within(screen.getByRole('form', { name: 'Edit Greenhouse heat' }));
  expect((form.getByLabelText('Critical value') as HTMLInputElement).value).toBe('35');
  await fireEvent.input(form.getByLabelText('Critical value'), { target: { value: '20' } });
  api.fail = new ApiError(422, 'levels: the values of levels that are on must rise');
  await fireEvent.click(form.getByRole('button', { name: 'Save rule' }));
  await settle();
  expect(api.sent.map((s) => [s.method, s.path])).toEqual([
    ['PUT', '/alert-rules/greenhouse-heat'],
  ]);
  expect(form.getByRole('alert').textContent).toBe(
    'Not saved: levels: the values of levels that are on must rise',
  );
  expect((form.getByLabelText('Critical value') as HTMLInputElement).value).toBe('20');
  expect(text(screen.getAllByRole('list')[0]!)).toContain('critical 35');
});

test('deleting a rule asks first, then removes it', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Delete Greenhouse heat' }));
  await settle();
  const d = dialog('Its active alerts resolve');
  expect(d.open).toBe(true);
  expect(api.sent).toEqual([]);
  api.gets['/alerts/settings'] = config({ rules: [] });
  await fireEvent.click(within(d).getByRole('button', { name: 'Delete' }));
  await settle();
  expect(api.sent).toEqual([
    { method: 'DELETE', path: '/alert-rules/greenhouse-heat', body: undefined },
  ]);
  expect(screen.getByText('No rules.')).toBeTruthy();
  expect(screen.getByRole('status').textContent).toBe('Rule Greenhouse heat deleted.');
});

test('a rule whose device is gone says so, and its form keeps the device', async () => {
  api.gets['/alerts/settings'] = config({
    rules: [{ ...RULE, device: 'lost_sensor', device_found: false }],
  });
  await managed();
  expect(screen.getByText('device not found')).toBeTruthy();
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
  const device = screen.getByLabelText('Device') as HTMLSelectElement;
  expect(device.value).toBe('lost_sensor');
  expect(device.selectedOptions[0]!.textContent).toBe('lost_sensor (not found)');
});

test('reloads on the site event, keeping unsaved settings edits', async () => {
  await managed();
  await fireEvent.input(field('Below percent'), { target: { value: '15' } });
  api.gets['/alerts/settings'] = config({ rules: [{ ...RULE, name: 'Renamed elsewhere' }] });
  app.site = site('database'); // what reloadSite does on the `site` event
  await settle();
  expect(screen.getByRole('button', { name: 'Edit Renamed elsewhere' })).toBeTruthy();
  expect(field('Below percent').value).toBe('15');
});

test('the form takes focus, and gives it back to what opened it', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Add rule' }));
  await settle();
  expect(document.activeElement).toBe(screen.getByLabelText('Name'));
  await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await settle();
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Add rule' }));

  await fireEvent.click(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
  await settle();
  await fireEvent.click(screen.getByRole('button', { name: 'Save rule' }));
  await settle();
  expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
});

test('after a delete, focus moves to the rules heading', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Delete Greenhouse heat' }));
  await settle();
  api.gets['/alerts/settings'] = config({ rules: [] });
  await fireEvent.click(
    within(dialog('Its active alerts resolve')).getByRole('button', { name: 'Delete' }),
  );
  await settle();
  expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Rules' }));
});

test('a rule naming a known device by friendly name shows that device', async () => {
  api.gets['/alerts/settings'] = config({ rules: [{ ...RULE, device: 'greenhouse_th' }] });
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
  const device = screen.getByLabelText('Device') as HTMLSelectElement;
  expect(device.value).toBe('greenhouse_th');
  expect(device.selectedOptions[0]!.textContent!.trim()).toBe(
    'Greenhouse sensor (named greenhouse_th)',
  );
});

test('a save whose reload fails says so rather than that it saved', async () => {
  await managed();
  await fireEvent.click(screen.getByRole('button', { name: 'Edit Greenhouse heat' }));
  api.gets['/alerts/settings'] = new ApiError(500, 'database unavailable');
  await fireEvent.click(screen.getByRole('button', { name: 'Save rule' }));
  await settle();
  expect(screen.getByRole('alert').textContent).toBe('database unavailable');
  expect(screen.getByRole('status').textContent).toBe('');
});

test('the battery percent takes a decimal, as the file and the API do', async () => {
  await managed();
  const percent = field('Below percent');
  await fireEvent.input(percent, { target: { value: '12.5' } });
  expect(percent.validity.stepMismatch).toBe(false);
});

// docs/specs/firmware-updates.md, Behavior 15.
test('the firmware alert has its own group after Battery low', async () => {
  await managed();
  const groups = [...document.querySelectorAll('fieldset > legend')].map((l) => l.textContent);
  expect(groups.indexOf('Firmware update available')).toBe(groups.indexOf('Battery low') + 1);
  const firmware = within(screen.getByRole('group', { name: 'Firmware update available' }));
  const on = firmware.getByRole('checkbox', { name: 'On' }) as HTMLInputElement;
  expect(on.checked).toBe(false);
  await fireEvent.click(on);
  await fireEvent.change(firmware.getByLabelText('Severity'), { target: { value: 'warning' } });
  const saved = { ...SETTINGS, firmware_update: { on: true, severity: 'warning' } };
  api.answer = config({ settings: saved as AlertSettings });
  await fireEvent.click(screen.getByRole('button', { name: 'Save alert settings' }));
  await settle();
  expect(api.sent).toEqual([
    { method: 'PATCH', path: '/alerts/settings', body: { ...saved, not_followed: NOT_FOLLOWED } },
  ]);
});

// docs/specs/automation-not-followed.md, Behavior 5.
test('the not-followed alert has its own group after the firmware one, and saves', async () => {
  await managed();
  const groups = [...document.querySelectorAll('fieldset > legend')].map((l) => l.textContent);
  expect(groups.indexOf('Device not following its automation')).toBe(
    groups.indexOf('Firmware update available') + 1,
  );
  const g = within(screen.getByRole('group', { name: 'Device not following its automation' }));
  const on = g.getByRole('checkbox', { name: 'On' }) as HTMLInputElement;
  expect(on.checked).toBe(true);
  const after = g.getByLabelText('After') as HTMLInputElement;
  expect(after.value).toBe('10m');
  expect(after.required).toBe(true);
  const hint = document.getElementById(after.getAttribute('aria-describedby')!)!;
  expect(hint.textContent).toBe('It fires at the first retry after this time.');
  await fireEvent.click(on);
  await fireEvent.change(g.getByLabelText('Severity'), { target: { value: 'critical' } });
  await fireEvent.input(after, { target: { value: '30m' } });
  const nf = { on: false, severity: 'critical', after: '30m' } as NotFollowed;
  api.answer = config({ not_followed: nf });
  await fireEvent.click(screen.getByRole('button', { name: 'Save alert settings' }));
  await settle();
  expect(api.sent).toEqual([
    { method: 'PATCH', path: '/alerts/settings', body: { ...SETTINGS, not_followed: nf } },
  ]);
});
