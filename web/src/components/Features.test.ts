// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Features as FeaturesBody, Site } from '../lib/types';
import { transportEntry } from '../testing/transports';
import Features from './Features.svelte';

const api = vi.hoisted(() => ({
  gets: {} as Record<string, unknown>,
  sent: [] as { method: string; path: string; body: unknown }[],
  fail: null as Error | null,
  answer: null as unknown,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) => Promise.resolve(api.gets[path]),
  send: (method: string, path: string, body?: unknown) => {
    api.sent.push({ method, path, body });
    return api.fail ? Promise.reject(api.fail) : Promise.resolve(api.answer);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));
const AT = '2026-12-04T18:30:00Z';

function body(over: Partial<FeaturesBody> = {}): FeaturesBody {
  const change = (value: boolean) => ({ by: 'admin@example.com', at: AT, value });
  return {
    source: 'database',
    control: false,
    pairing: true,
    metrics: false,
    firmware: false,
    changed: {
      control: change(false),
      pairing: change(true),
      metrics: change(false),
      firmware: change(false),
    },
    ...over,
  };
}

function site(source: 'config' | 'database', transports = [transportEntry()]): Site {
  return {
    features_source: source,
    timezone: 'UTC',
    app_name: 'Sensable',
    transports,
  } as unknown as Site;
}

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  HTMLDialogElement.prototype.close = function (this: HTMLDialogElement) {
    this.open = false;
    this.dispatchEvent(new Event('close'));
  };
  api.gets = {};
  api.sent = [];
  api.fail = null;
  api.answer = null;
  app.me = null;
  app.reloadSite = vi.fn(() => Promise.resolve());
});

const dialog = (name: string) =>
  [...document.querySelectorAll('dialog')].find((d) => d.textContent!.includes(name))!;
const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ');

test('before the switch it offers the switch, listing what it copies', async () => {
  app.site = site('config');
  api.gets['/features/import'] = { control: false, pairing: true, metrics: true };
  render(Features);
  expect(screen.queryByRole('checkbox')).toBeNull();
  await fireEvent.click(screen.getByRole('button', { name: 'Manage features in Sensable' }));
  await settle();
  const d = dialog('This copies these values');
  expect(d.open).toBe(true);
  expect(text(d)).toContain('Device control: off');
  expect(text(d)).toContain('Pairing: on');
  expect(text(d)).toContain('Metrics: on');
  expect(text(d)).toContain('This is one-way');
  await fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
  await settle();
  expect(api.sent).toEqual([{ method: 'POST', path: '/features/import', body: undefined }]);
  expect(app.reloadSite).toHaveBeenCalled();
  expect(screen.getByRole('status').textContent).toContain('managed in Sensable now');
});

test('after the switch, a checkbox per setting with its last change', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  render(Features);
  await settle();
  const control = screen.getByRole('checkbox', { name: 'Device control' }) as HTMLInputElement;
  const pairing = screen.getByRole('checkbox', { name: 'Pairing' }) as HTMLInputElement;
  const metrics = screen.getByRole('checkbox', { name: 'Metrics' }) as HTMLInputElement;
  expect([control.checked, pairing.checked, metrics.checked]).toEqual([false, true, false]);
  const hint = document.getElementById(control.getAttribute('aria-describedby')!)!;
  expect(text(hint)).toContain('Turned off by admin@example.com, Dec 4, 2026');
  expect(text(document.getElementById(pairing.getAttribute('aria-describedby')!)!)).toContain(
    'Turned on by admin@example.com',
  );
});

// docs/specs/transports.md, Assumptions: the switch for pairing shows only while a transport with
// `pairing` is enabled.
test.each([
  ['no enabled transport has pairing', [transportEntry({ capabilities: ['rename'] })]],
  ['no transport is enabled', []],
])('leaves out the Pairing switch while %s', async (_, transports) => {
  app.site = site('database', transports);
  api.gets['/features'] = body();
  render(Features);
  await settle();
  expect(screen.queryByRole('checkbox', { name: 'Pairing' })).toBeNull();
  expect(screen.getByRole('checkbox', { name: 'Device control' })).toBeTruthy();
  expect(screen.getByRole('checkbox', { name: 'Metrics' })).toBeTruthy();
});

test('turning control on asks first, and saves only when confirmed', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  api.answer = body({ control: true });
  render(Features);
  await settle();
  const control = screen.getByRole('checkbox', { name: 'Device control' }) as HTMLInputElement;
  await fireEvent.click(control);
  const d = dialog('Operators will be able to switch writable devices');
  expect(d.textContent!.replace(/\s+/g, ' ')).toContain('change the settings stored on devices');
  expect(d.open).toBe(true);
  expect(api.sent).toEqual([]);
  await fireEvent.click(screen.getByRole('button', { name: 'Turn on' }));
  await settle();
  expect(api.sent).toEqual([{ method: 'PATCH', path: '/features', body: { control: true } }]);
  expect(control.checked).toBe(true);
  expect(screen.getByRole('status').textContent).toBe('Device control is on.');
});

test('cancelling the confirmation leaves it off and saves nothing', async () => {
  app.site = site('database');
  api.gets['/features'] = body({ pairing: false });
  render(Features);
  await settle();
  const pairing = screen.getByRole('checkbox', { name: 'Pairing' }) as HTMLInputElement;
  await fireEvent.click(pairing);
  expect(dialog('let new devices join').open).toBe(true);
  await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
  await settle();
  expect(pairing.checked).toBe(false);
  expect(api.sent).toEqual([]);
});

test('turning a feature off, or metrics on, saves without asking', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  api.answer = body({ pairing: false });
  render(Features);
  await settle();
  await fireEvent.click(screen.getByRole('checkbox', { name: 'Pairing' }));
  await settle();
  api.answer = body({ pairing: false, metrics: true });
  await fireEvent.click(screen.getByRole('checkbox', { name: 'Metrics' }));
  await settle();
  expect(api.sent.map((s) => s.body)).toEqual([{ pairing: false }, { metrics: true }]);
  expect([...document.querySelectorAll('dialog')].some((d) => d.open)).toBe(false);
});

test('a failed save says so and shows the stored value again', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  api.fail = new ApiError(409, 'features come from config/sensable.yaml');
  render(Features);
  await settle();
  const pairing = screen.getByRole('checkbox', { name: 'Pairing' }) as HTMLInputElement;
  await fireEvent.click(pairing);
  await settle();
  expect(pairing.checked).toBe(true);
  expect(screen.getByRole('alert').textContent).toBe(
    'Not saved: features come from config/sensable.yaml',
  );
  expect(screen.getByRole('status').textContent).toBe('');
});

test('reloads on the site event, so another admin’s change shows', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  render(Features);
  await settle();
  const metrics = screen.getByRole('checkbox', { name: 'Metrics' }) as HTMLInputElement;
  expect(metrics.checked).toBe(false);
  const other = { by: 'other@example.com', at: AT, value: true };
  api.gets['/features'] = body({ metrics: true, changed: { ...body().changed, metrics: other } });
  app.site = site('database'); // what reloadSite does on the `site` event
  await settle();
  expect(metrics.checked).toBe(true);
  expect(text(document.getElementById(metrics.getAttribute('aria-describedby')!)!)).toContain(
    'Turned on by other@example.com',
  );
});

test("the switch's button, dialog and announcement use the app's own name (app-name.md)", async () => {
  app.site = { ...site('config'), app_name: 'Garden Sense' };
  api.gets['/features/import'] = { control: false, pairing: true, metrics: true };
  render(Features);
  await fireEvent.click(screen.getByRole('button', { name: 'Manage features in Garden Sense' }));
  await settle();
  const d = dialog('This copies these values');
  expect(text(d)).toContain("into Garden Sense's database");
  expect(text(d)).toContain('Manage features in Garden Sense');
  await fireEvent.click(screen.getByRole('button', { name: 'Switch' }));
  await settle();
  expect(screen.getByRole('status').textContent).toContain('managed in Garden Sense now');
  // The file's name, config/sensable.yaml, stays as it is.
  expect(document.body.textContent).not.toMatch(/(?<![/.\w])Sensable(?![.\w])/);
});

// docs/specs/firmware-updates.md, Behavior 19.
test.each([
  ['no enabled transport has firmware', [transportEntry({ capabilities: ['rename'] })]],
  ['no transport is enabled', []],
])('leaves out the Firmware updates switch while %s', async (_, transports) => {
  app.site = site('database', transports);
  api.gets['/features'] = body();
  render(Features);
  await settle();
  expect(screen.queryByRole('checkbox', { name: 'Firmware updates' })).toBeNull();
});

test('the Firmware updates switch saves at once', async () => {
  app.site = site('database');
  api.gets['/features'] = body();
  api.answer = body({ firmware: true });
  render(Features);
  await settle();
  const firmware = screen.getByRole('checkbox', { name: 'Firmware updates' }) as HTMLInputElement;
  expect(firmware.checked).toBe(false);
  await fireEvent.click(firmware);
  await settle();
  expect(api.sent).toEqual([{ method: 'PATCH', path: '/features', body: { firmware: true } }]);
  expect(firmware.checked).toBe(true);
});
