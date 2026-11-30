// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Location, Panel, Site } from '../lib/types';
import type { PanelKind } from '../panels/kind';
import { probe, probeOther } from '../testing/probes';
import PanelEditor from './PanelEditor.svelte';

const kinds = vi.hoisted(() => ({}) as Record<string, PanelKind>);
vi.mock('../panels/registry', () => ({ PANEL_KINDS: kinds }));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
const refuse = vi.hoisted(() => ({ next: null as Error | null }));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    const e = refuse.next;
    refuse.next = null;
    return e ? Promise.reject(e) : Promise.resolve({ id: 'p1' });
  },
}));

const greenhouse: Location = { id: 'greenhouse', name: 'Greenhouse', parent: null };

const PROBE: Panel = {
  kind: 'probe',
  id: 'p1',
  location_id: 'greenhouse',
  title: 'Probe one',
  available: true,
  placed: true,
  installed: true,
  settings: { value: 'stored' },
};

const GONE: Panel = {
  kind: 'gone',
  id: 'g1',
  location_id: 'greenhouse',
  title: 'Gone one',
  available: false,
  placed: true,
  installed: false,
  settings: null,
};

const settle = () => new Promise((done) => setTimeout(done));
const last = () => sent.at(-1)!;

beforeEach(() => {
  sent.length = 0;
  refuse.next = null;
  for (const k of Object.keys(kinds)) delete kinds[k];
  Object.assign(kinds, { probe, probe_other: probeOther });
  app.site = { locations: [greenhouse] } as unknown as Site;
  app.devices = {};
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

describe('the panel list', () => {
  test('marks an unavailable panel', () => {
    render(PanelEditor, { location: greenhouse, panels: [{ ...PROBE, available: false }] });
    const row = screen.getByRole('listitem');
    expect(row.textContent!.replace(/\s+/g, ' ')).toContain('Probe one (unavailable)');
  });
});

describe('editing a panel', () => {
  test("fills the kind's fields from the panel and sends what the kind writes", async () => {
    render(PanelEditor, { location: greenhouse, panels: [PROBE] });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Probe one' }));
    const f = screen.getByRole('form');
    expect(within(f).queryByLabelText('Kind')).toBeNull();
    const value = within(f).getByLabelText('Probe value') as HTMLInputElement;
    expect(value.value).toBe('stored');
    await fireEvent.input(value, { target: { value: 'changed' } });
    await fireEvent.click(within(f).getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last()).toEqual({
      method: 'PUT',
      path: '/panels/p1',
      body: { location_id: 'greenhouse', title: 'Probe one', settings: { value: 'changed' } },
    });
  });
});

describe('adding a panel', () => {
  test('offers the installed kinds, the first by default, and sends its kind', async () => {
    render(PanelEditor, { location: greenhouse, panels: [] });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    const kind = screen.getByLabelText('Kind') as HTMLSelectElement;
    expect([...kind.options].map((o) => [o.value, o.textContent])).toEqual([
      ['probe', 'Probe'],
      ['probe_other', 'Other probe'],
    ]);
    expect(kind.value).toBe('probe');
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Climate' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last()).toEqual({
      method: 'POST',
      path: '/panels',
      body: { kind: 'probe', location_id: 'greenhouse', title: 'Climate', settings: { value: '' } },
    });
  });

  test('a kind picked while adding starts from its own empty fields', async () => {
    render(PanelEditor, { location: greenhouse, panels: [] });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    await fireEvent.input(screen.getByLabelText('Probe value'), { target: { value: 'typed' } });
    await fireEvent.change(screen.getByLabelText('Kind'), { target: { value: 'probe_other' } });
    expect((screen.getByLabelText('Probe value') as HTMLInputElement).value).toBe('other');
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Other' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last().body).toEqual({
      kind: 'probe_other',
      location_id: 'greenhouse',
      title: 'Other',
      settings: { other: 'other' },
    });
  });

  test('announces a refusal', async () => {
    refuse.next = new ApiError(422, 'settings.value: a probe holds at most two units');
    render(PanelEditor, { location: greenhouse, panels: [] });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Climate' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();
    expect(screen.getByRole('alert').textContent).toContain('at most two units');
  });

  test('with no kind installed, hides Add panel and says so', () => {
    for (const k of Object.keys(kinds)) delete kinds[k];
    render(PanelEditor, { location: greenhouse, panels: [GONE] });
    expect(screen.queryByRole('button', { name: 'Add panel' })).toBeNull();
    expect(screen.getByText('No panel kind is installed.')).toBeTruthy();
  });
});

describe('a panel of a kind not installed', () => {
  test('offers only Remove and reorder', async () => {
    render(PanelEditor, { location: greenhouse, panels: [PROBE, GONE] });
    const row = screen.getAllByRole('listitem')[1]!;
    expect(
      within(row)
        .getAllByRole('button')
        .map((b) => b.getAttribute('aria-label')),
    ).toEqual(['Move Gone one up', 'Move Gone one down', 'Remove Gone one']);
    expect(screen.getByRole('button', { name: 'Edit Probe one' })).toBeTruthy();

    await fireEvent.click(within(row).getByRole('button', { name: 'Move Gone one up' }));
    await settle();
    expect(last()).toEqual({
      method: 'PUT',
      path: '/locations/greenhouse/panel-order',
      body: { ids: ['g1', 'p1'] },
    });
  });
});
