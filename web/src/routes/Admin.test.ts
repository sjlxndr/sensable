// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Site } from '../lib/types';
import AdminPage from './Admin.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));
// Every list is empty; the site's settings have the shape GET /site/settings always returns.
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) =>
    Promise.resolve(
      path === '/site/settings'
        ? {
            user_defaults: {
              push: {
                enabled: true,
                min_severity: 'warning',
                resolved: true,
                sticky_critical: true,
              },
              display: { theme: 'system', clock: null, range_hours: 24 },
            },
            branding: {
              description: 'Zigbee sensor monitoring and alerts',
              theme_color: '#0f1416',
            },
            site: { name: 'Test Site', timezone: 'America/Chicago' },
            site_source: 'config',
            units: { temperature: 'celsius' },
            retention: { raw_messages: '14d', readings: '90d' },
            units_retention_source: 'config',
          }
        : [],
    ),
}));

const me = (roles: string[]) => testMe(roles);

const site = (pairing: boolean) =>
  ({
    locations: [{ id: 'greenhouse', name: 'Greenhouse', parent: null }],
    locations_source: 'database',
    device_settings_source: 'database',
    features: { control: false, pairing, push: false },
    bridge: { state: 'online', mqtt_connected: true, permit_join: false },
  }) as unknown as Site;

const sections = () => screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent);

beforeEach(() => {
  app.panels = [];
  app.devices = {};
});

describe('the Administration page', () => {
  test('shows an admin every section in order, Pair devices while pairing is on', () => {
    app.site = site(true);
    app.me = me(['admin']);
    render(AdminPage);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Administration');
    expect(sections()).toEqual([
      'Pair devices',
      'Set up devices',
      'Edit panels',
      'Panels with a missing location',
      'Device settings',
      'Features',
      'Alerts',
      'Site',
      'Locations',
    ]);
  });

  test('opens the panel editor on the location its address names', () => {
    app.site = {
      ...site(false),
      locations: [
        { id: 'greenhouse', name: 'Greenhouse', parent: null },
        { id: 'shed', name: 'Shed', parent: null },
      ],
    } as unknown as Site;
    app.me = me(['admin']);
    history.replaceState({}, '', '/admin?location=shed');
    try {
      render(AdminPage);
      expect((screen.getByLabelText('Show panels of') as HTMLSelectElement).value).toBe('shed');
    } finally {
      history.replaceState({}, '', '/');
    }
  });

  test('leaves Pair devices out while pairing is off', () => {
    app.site = site(false);
    app.me = me(['admin']);
    render(AdminPage);
    expect(sections()).toEqual([
      'Set up devices',
      'Edit panels',
      'Panels with a missing location',
      'Device settings',
      'Features',
      'Alerts',
      'Site',
      'Locations',
    ]);
  });

  test('tells anyone else it is for admins, and shows no section', () => {
    app.site = site(true);
    app.me = me(['operator']);
    render(AdminPage);
    expect(screen.getByText('Administration is for admins.')).toBeTruthy();
    expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([]);
  });

  test('shows only its heading while the principal is not known', () => {
    app.site = site(true);
    app.me = null;
    render(AdminPage);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Administration');
    expect(screen.queryByText('Administration is for admins.')).toBeNull();
    expect(screen.queryAllByRole('heading', { level: 2 })).toEqual([]);
  });
});
