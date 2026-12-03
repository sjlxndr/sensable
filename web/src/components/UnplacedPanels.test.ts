// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Panel, Site } from '../lib/types';
import UnplacedPanels from './UnplacedPanels.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    return Promise.resolve({});
  },
}));

const LOST: Panel = {
  kind: 'probe',
  id: 'shed-probe',
  location_id: 'shed',
  title: 'Shed probe',
  available: true,
  placed: false,
  installed: true,
  settings: { value: 'kept' },
};

const GONE: Panel = {
  kind: 'gone',
  id: 'shed-gone',
  location_id: 'shed',
  title: 'Shed gone',
  available: false,
  placed: false,
  installed: false,
  settings: null,
};

const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  sent.length = 0;
  app.site = {
    device_settings_source: 'database',
    locations: [
      { id: 'greenhouse', name: 'Greenhouse' },
      { id: 'porch', name: 'Porch' },
    ],
  } as unknown as Site;
  app.panels = [LOST];
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

test('is headed as panels with a missing location', () => {
  render(UnplacedPanels);
  expect(screen.getByRole('heading', { level: 2 }).textContent).toBe(
    'Panels with a missing location',
  );
});

test('moves an unplaced panel, sending back the settings its kind reads', async () => {
  render(UnplacedPanels);
  expect(screen.getByRole('listitem').textContent).toContain('Shed probe (names shed)');
  await fireEvent.change(screen.getByLabelText('Location for Shed probe'), {
    target: { value: 'porch' },
  });
  await fireEvent.click(screen.getByRole('button', { name: 'Move Shed probe' }));
  await settle();

  expect(sent).toEqual([
    {
      method: 'PUT',
      path: '/panels/shed-probe',
      body: { location_id: 'porch', title: 'Shed probe', settings: { value: 'kept' } },
    },
  ]);
  expect(screen.getByRole('status').textContent).toBe('Moved Shed probe to Porch.');
});

test('offers only Remove for a panel of a kind not installed', () => {
  app.panels = [GONE];
  render(UnplacedPanels);
  const row = screen.getByRole('listitem');
  expect(row.textContent).toContain('Shed gone (names shed)');
  expect(within(row).queryByLabelText('Location for Shed gone')).toBeNull();
  expect(
    within(row)
      .getAllByRole('button')
      .map((b) => b.getAttribute('aria-label')),
  ).toEqual(['Remove Shed gone']);
});
