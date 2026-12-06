// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import UnplacedPanels from '../../../components/UnplacedPanels.svelte';
import { app } from '../../../lib/state.svelte';
import type { Panel, Site } from '../../../lib/types';

// jsdom has no canvas: uPlot, which the registry's chart kind imports, is replaced by a stand-in.
vi.mock('uplot', () => ({ default: class {} }));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    return Promise.resolve({});
  },
}));

const LOST: Panel = {
  kind: 'chart',
  id: 'shed-temps',
  location_id: 'shed',
  title: 'Shed temperatures',
  available: true,
  placed: false,
  installed: true,
  settings: {
    lines: [
      { device: '0xth', property: 'temperature', label: 'Inside', color: null, available: true },
      { device: '0xout', property: 'temperature', label: null, color: null, available: false },
    ],
    shade: [{ device: '0xplug', name: 'Heater', available: false }],
  },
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

test('moves an unplaced chart panel, keeping every line and shaded appliance it holds', async () => {
  render(UnplacedPanels);
  expect(screen.getByRole('listitem').textContent).toContain('Shed temperatures (names shed)');
  await fireEvent.change(screen.getByLabelText('Location for Shed temperatures'), {
    target: { value: 'porch' },
  });
  await fireEvent.click(screen.getByRole('button', { name: 'Move Shed temperatures' }));
  await settle();

  expect(sent).toEqual([
    {
      method: 'PUT',
      path: '/panels/shed-temps',
      body: {
        location_id: 'porch',
        title: 'Shed temperatures',
        settings: {
          lines: [
            { device: '0xth', property: 'temperature', label: 'Inside' },
            { device: '0xout', property: 'temperature' },
          ],
          shade: ['0xplug'],
        },
      },
    },
  ]);
  expect(screen.getByRole('status').textContent).toBe('Moved Shed temperatures to Porch.');
});
