// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Site, SiteSettings } from '../lib/types';
import SiteSettingsSection from './SiteSettings.svelte';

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

const BUILT_IN: SiteSettings = {
  user_defaults: {
    push: { enabled: true, min_severity: 'warning', resolved: true, sticky_critical: true },
    display: { theme: 'system', clock: null, range_hours: 24 },
  },
  branding: { description: 'Zigbee sensor monitoring and alerts', theme_color: '#0f1416' },
};

let answer: SiteSettings;

beforeEach(() => {
  answer = structuredClone(BUILT_IN);
  calls.get.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  calls.send.mockReset().mockImplementation(() => Promise.resolve(structuredClone(answer)));
  app.site = { name: 'My Garden' } as unknown as Site;
});

const group = (name: string) => within(screen.getByRole('group', { name }));
const defaults = () => group("Defaults for each user's preferences");
const installed = () => group('Installed app');

async function shown(): Promise<void> {
  render(SiteSettingsSection);
  await settle();
}

test('shows the values in force under a Site heading', async () => {
  await shown();
  expect(calls.get).toHaveBeenCalledWith('/site/settings');
  expect(screen.getByRole('heading', { level: 2, name: 'Site' })).toBeTruthy();
  const d = defaults();
  expect((d.getByLabelText('Send alerts') as HTMLInputElement).checked).toBe(true);
  expect((d.getByLabelText('Minimum severity') as HTMLSelectElement).value).toBe('warning');
  expect((d.getByLabelText('Theme') as HTMLSelectElement).value).toBe('system');
  expect((d.getByLabelText('Clock') as HTMLSelectElement).value).toBe('');
  expect((d.getByLabelText('Chart range') as HTMLSelectElement).value).toBe('24');
  expect(d.getByText(/a preference a user has saved is theirs/i)).toBeTruthy();
  const i = installed();
  expect((i.getByLabelText('Description') as HTMLInputElement).value).toBe(
    'Zigbee sensor monitoring and alerts',
  );
  expect((i.getByLabelText('Theme color') as HTMLInputElement).value).toBe('#0f1416');
  expect(i.getByText(/anyone who can reach zbui can read/i)).toBeTruthy();
});

test('saving the defaults sends that group and announces it', async () => {
  await shown();
  const d = defaults();
  await fireEvent.change(d.getByLabelText('Minimum severity'), { target: { value: 'critical' } });
  await fireEvent.change(d.getByLabelText('Theme'), { target: { value: 'dark' } });
  await fireEvent.change(d.getByLabelText('Clock'), { target: { value: '24h' } });
  await fireEvent.change(d.getByLabelText('Chart range'), { target: { value: '168' } });
  await fireEvent.click(d.getByLabelText('Also notify when an alert clears'));
  await fireEvent.click(d.getByRole('button', { name: 'Save defaults' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    user_defaults: {
      push: { enabled: true, min_severity: 'critical', resolved: false, sticky_critical: true },
      display: { theme: 'dark', clock: '24h', range_hours: 168 },
    },
  });
  expect(screen.getByRole('status').textContent).toBe('Defaults saved.');
});

test("saving the installed app's details sends that group and announces it", async () => {
  await shown();
  const i = installed();
  await fireEvent.input(i.getByLabelText('Description'), {
    target: { value: 'Greenhouse watch' },
  });
  await fireEvent.input(i.getByLabelText('Theme color'), { target: { value: '#224466' } });
  await fireEvent.click(i.getByRole('button', { name: 'Save app details' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PATCH', '/site/settings', {
    branding: { description: 'Greenhouse watch', theme_color: '#224466' },
  });
  expect(screen.getByRole('status').textContent).toBe('App details saved.');
});

test('a refusal shows the reason in its group and keeps what was typed', async () => {
  await shown();
  const i = installed();
  await fireEvent.input(i.getByLabelText('Description'), { target: { value: 'two words' } });
  calls.send.mockRejectedValueOnce(new ApiError(422, 'description: must be one line'));
  await fireEvent.click(i.getByRole('button', { name: 'Save app details' }));
  await settle();
  expect(i.getByRole('alert').textContent).toContain('must be one line');
  expect((i.getByLabelText('Description') as HTMLInputElement).value).toBe('two words');
  expect(defaults().queryByRole('alert')).toBeNull();
});

test('a reload on the site event keeps a group with unsaved edits', async () => {
  await shown();
  await fireEvent.input(installed().getByLabelText('Description'), {
    target: { value: 'Typing' },
  });
  answer.branding.description = 'Changed elsewhere';
  answer.user_defaults.display.theme = 'dark';
  app.site = { name: 'My Garden' } as unknown as Site;
  await settle();
  expect(calls.get).toHaveBeenCalledTimes(2);
  expect((installed().getByLabelText('Description') as HTMLInputElement).value).toBe('Typing');
  expect((defaults().getByLabelText('Theme') as HTMLSelectElement).value).toBe('dark');
});
