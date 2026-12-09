// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Location, Panel, Site } from '../lib/types';
import Dashboard from './Dashboard.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));

const greenhouse: Location = { id: 'greenhouse', name: 'Greenhouse', parent: null };
const porch: Location = { id: 'porch', name: 'Porch', parent: null };

const panel = (id: string, title: string, location_id: string | null, extra = {}): Panel => ({
  kind: 'probe',
  id,
  location_id,
  title,
  available: true,
  placed: true,
  installed: true,
  settings: { value: 'x' },
  ...extra,
});

const dev = (id: string, label: string, location: Location | null): Device =>
  ({
    id,
    transport: 'probe',
    friendly_name: id,
    label,
    location,
    type: null,
    model: null,
    vendor: null,
    description: null,
    power_source: null,
    battery_powered: false,
    in_catalog: true,
    availability: null,
    last_seen: null,
    properties: [],
    state: {},
    stale_after: null,
    designation: null,
    card_properties: null,
    stored_label: null,
    firmware: null,
  }) as Device;

/** Every heading on the page, as `h<level> <text>`. */
const outline = () =>
  [...document.querySelectorAll('h1, h2, h3')].map(
    (h) => `${h.tagName.toLowerCase()} ${h.textContent!.replace(/\s+/g, ' ').trim()}`,
  );

beforeEach(() => {
  app.site = { name: 'Test Site', locations: [greenhouse, porch] } as unknown as Site;
  app.me = null;
  app.panels = [];
  app.devices = {
    th: dev('th', 'Greenhouse sensor', greenhouse),
    out: dev('out', 'Outdoor sensor', porch),
    loose: dev('loose', 'Loose plug', null),
  };
});

describe('the home page', () => {
  // docs/specs/user-prefs.md, rule 6
  test("starts at the user's saved range", () => {
    app.me = testMe(['viewer'], { display: { range_hours: 8760 } });
    app.panels = [panel('cmp', 'Compare', null)];
    render(Dashboard);
    expect(screen.getByText('Probe drawing over 8760 hours')).toBeTruthy();
  });

  test('is headed as the home page', () => {
    render(Dashboard);
    expect(screen.getByRole('heading', { level: 1 }).textContent).toBe('Test Site: home');
  });

  test('draws home panels first, then panels in place of a location’s devices', () => {
    app.panels = [panel('cmp', 'Compare', null), panel('temps', 'Temperatures', 'greenhouse')];
    render(Dashboard);
    expect(outline()).toEqual([
      'h1 Test Site: home',
      'h2 Compare',
      'h2 Greenhouse',
      'h3 Temperatures',
      'h2 Porch',
      'h3 Outdoor sensor',
      'h2 Other devices',
      'h3 Loose plug',
    ]);
    expect(screen.queryByText('Greenhouse sensor')).toBeNull();
    expect(screen.getByRole('region', { name: 'Compare' }).textContent).toContain(
      'Probe drawing over 24 hours',
    );
  });

  test('puts no location heading over the home panels', () => {
    app.panels = [panel('cmp', 'Compare', null)];
    render(Dashboard);
    const section = screen.getByRole('region', { name: 'Compare' });
    expect(section.closest('section[aria-labelledby^="loc-"]')).toBeNull();
  });

  test('shows a location’s devices when it has no panels', () => {
    render(Dashboard);
    expect(outline()).toEqual([
      'h1 Test Site: home',
      'h2 Greenhouse',
      'h3 Greenhouse sensor',
      'h2 Porch',
      'h3 Outdoor sensor',
      'h2 Other devices',
      'h3 Loose plug',
    ]);
  });

  test('draws unavailable and not-installed panels as notes under h3, in place of devices', () => {
    app.panels = [
      panel('off', 'Off one', 'greenhouse', { available: false, settings: null }),
      panel('gone', 'Gone one', 'porch', { kind: 'gone', installed: false, available: false }),
    ];
    render(Dashboard);
    expect(outline()).toEqual([
      'h1 Test Site: home',
      'h2 Greenhouse',
      'h3 Off one',
      'h2 Porch',
      'h3 Gone one',
      'h2 Other devices',
      'h3 Loose plug',
    ]);
    expect(screen.getByText("None of this panel's devices are available.")).toBeTruthy();
    expect(screen.queryByText('Greenhouse sensor')).toBeNull();
  });

  test('draws a home panel that cannot be drawn as a note under h2', () => {
    app.panels = [panel('cmp', 'Compare', null, { available: false, settings: null })];
    render(Dashboard);
    expect(outline().slice(0, 2)).toEqual(['h1 Test Site: home', 'h2 Compare']);
    expect(screen.getByText("None of this panel's devices are available.")).toBeTruthy();
  });

  test('offers the time range for a note in a location group, and applies the pick', async () => {
    app.panels = [
      panel('off', 'Off one', 'greenhouse', { available: false, settings: null }),
      panel('cmp', 'Compare', null),
      panel('temps', 'Temperatures', 'porch'),
    ];
    app.me = testMe(['viewer']);
    const { unmount } = render(Dashboard);
    await fireEvent.click(screen.getByRole('button', { name: '7 days' }));
    expect(screen.getByRole('region', { name: 'Compare' }).textContent).toContain('over 168 hours');
    expect(screen.getByRole('region', { name: 'Temperatures' }).textContent).toContain(
      'over 168 hours',
    );
    unmount();
    app.panels = [panel('off', 'Off one', 'greenhouse', { available: false, settings: null })];
    render(Dashboard);
    expect(screen.getByRole('group', { name: 'Time range' })).toBeTruthy();
  });

  test('offers the time range only when it draws a panel', () => {
    const { unmount } = render(Dashboard);
    expect(screen.queryByRole('group', { name: 'Time range' })).toBeNull();
    unmount();
    app.panels = [panel('cmp', 'Compare', null)];
    render(Dashboard);
    expect(screen.getByRole('group', { name: 'Time range' })).toBeTruthy();
  });

  test('says "No devices yet" only when it has nothing else to show', () => {
    app.devices = {};
    const { unmount } = render(Dashboard);
    expect(screen.getByRole('heading', { name: 'No devices yet' })).toBeTruthy();
    unmount();
    app.panels = [panel('cmp', 'Compare', null)];
    render(Dashboard);
    expect(screen.queryByRole('heading', { name: 'No devices yet' })).toBeNull();
  });
});
