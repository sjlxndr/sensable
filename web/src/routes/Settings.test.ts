// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Me, Site } from '../lib/types';
import SettingsPage from './Settings.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => Promise.resolve([]),
}));
vi.mock('../lib/push', async (actual) => ({
  ...(await actual<typeof import('../lib/push')>()),
  pushSupport: () => ({ ok: false, reason: 'unsupported' }),
}));

describe('Settings', () => {
  test("holds an admin's own settings and About, and no admin section", () => {
    app.site = {
      locations: [],
      units: { temperature: 'celsius' },
      timezone: 'UTC',
      device_settings_source: 'database',
      features: { control: false, pairing: true, push: false },
      bridge: { state: 'online', mqtt_connected: true },
    } as unknown as Site;
    app.me = {
      email: 'a@example.com',
      roles: ['admin'],
      prefs: { units: null, push: { enabled: false, min_severity: 'warning' } },
      vapid_public_key: null,
      push_subscriptions: [],
    } as unknown as Me;
    app.panels = [];
    render(SettingsPage);
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Account',
      'Display',
      'Notifications',
      'About',
    ]);
  });
});
