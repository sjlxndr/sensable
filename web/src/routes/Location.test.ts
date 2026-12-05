// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Me, Panel, Site } from '../lib/types';
import LocationPage from './Location.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));

const panel = (id: string, title: string, extra: Partial<Panel> = {}): Panel => ({
  kind: 'probe',
  id,
  location_id: 'greenhouse',
  title,
  available: true,
  placed: true,
  installed: true,
  settings: { value: 'x' },
  ...extra,
});

const section = (name: string) => screen.getByRole('region', { name });

beforeEach(() => {
  app.site = {
    locations: [{ id: 'greenhouse', name: 'Greenhouse', parent: null }],
    device_settings_source: 'config',
  } as unknown as Site;
  app.me = null;
  app.devices = {};
});

describe('panels on a location', () => {
  test("draws an available panel with its kind's component", () => {
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain('Probe drawing over 24 hours');
  });

  // docs/specs/user-prefs.md, rule 6
  test("starts at the user's saved range", () => {
    app.me = { roles: ['viewer'], prefs: { display: { range_hours: 720 } } } as unknown as Me;
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain('Probe drawing over 720 hours');
  });

  test("says when none of a panel's devices are available", () => {
    app.panels = [panel('p1', 'Probe one', { available: false, settings: null })];
    render(LocationPage, { id: 'greenhouse' });
    expect(section('Probe one').textContent).toContain(
      "None of this panel's devices are available.",
    );
  });

  test('shows no panel editor, even to an admin managing device settings in zbui', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = { roles: ['admin'] } as unknown as Me;
    app.panels = [panel('p1', 'Probe one')];
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('region', { name: 'Edit panels' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Add panel' })).toBeNull();
  });

  test('links an admin managing device settings in zbui to its panels on Administration', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = { roles: ['admin'] } as unknown as Me;
    render(LocationPage, { id: 'greenhouse' });
    const link = screen.getByRole('link', { name: 'Edit panels' });
    expect(link.getAttribute('href')).toBe('/admin?location=greenhouse');
  });

  test('gives the link to no admin while device settings are in the config', () => {
    app.me = { roles: ['admin'] } as unknown as Me;
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('link', { name: 'Edit panels' })).toBeNull();
  });

  test('gives the link to no operator', () => {
    app.site = { ...app.site!, device_settings_source: 'database' };
    app.me = { roles: ['operator'] } as unknown as Me;
    render(LocationPage, { id: 'greenhouse' });
    expect(screen.queryByRole('link', { name: 'Edit panels' })).toBeNull();
  });

  test("says when a panel's kind is not installed", () => {
    const gone = { kind: 'gone', installed: false, available: false, settings: null };
    app.panels = [panel('g1', 'Gone one', gone)];
    render(LocationPage, { id: 'greenhouse' });
    const text = section('Gone one').textContent!.replace(/\s+/g, ' ');
    expect(text).toContain("This panel's kind, gone, is not installed.");
    expect(section('Gone one').querySelector('code')?.textContent).toBe('gone');
  });
});
