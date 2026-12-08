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
const shed: Location = { id: 'shed', name: 'Shed', parent: null };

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

const IN_SHED: Panel = { ...PROBE, id: 's1', location_id: 'shed', title: 'Shed probe' };
const HOME: Panel = { ...PROBE, id: 'h1', location_id: null, title: 'Home probe' };

const settle = () => new Promise((done) => setTimeout(done));
const last = () => sent.at(-1)!;
const picker = () => screen.getByLabelText('Show panels of') as HTMLSelectElement;
const rows = () => screen.getAllByRole('listitem').map((li) => li.textContent!.trim());

function site(locations: Location[], source: 'config' | 'database' = 'database'): Site {
  return { locations, device_settings_source: source } as unknown as Site;
}

beforeEach(() => {
  sent.length = 0;
  refuse.next = null;
  for (const k of Object.keys(kinds)) delete kinds[k];
  Object.assign(kinds, { probe, probe_other: probeOther });
  app.site = site([greenhouse, shed]);
  app.panels = [];
  app.devices = {};
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

describe('the location select', () => {
  test("lists Home page, then every location in the site's order, and starts on Home page", () => {
    render(PanelEditor, { start: null });
    expect([...picker().options].map((o) => [o.value, o.textContent])).toEqual([
      ['', 'Home page'],
      ['greenhouse', 'Greenhouse'],
      ['shed', 'Shed'],
    ]);
    expect(picker().value).toBe('');
  });

  test('starts on a known location it is given, and on Home page for an unknown one', () => {
    const { unmount } = render(PanelEditor, { start: 'shed' });
    expect(picker().value).toBe('shed');
    unmount();
    render(PanelEditor, { start: 'nowhere' });
    expect(picker().value).toBe('');
  });

  test('on Home page, lists the home panels, and Add panel defaults to no location', async () => {
    app.panels = [PROBE, HOME];
    render(PanelEditor, { start: null });
    expect(rows()).toEqual([expect.stringContaining('Home probe')]);
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    const where = screen.getByLabelText('Location') as HTMLSelectElement;
    expect([...where.options].map((o) => [o.value, o.textContent])).toEqual([
      ['', 'None (home page)'],
      ['greenhouse', 'Greenhouse'],
      ['shed', 'Shed'],
    ]);
    expect(where.value).toBe('');
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Compare' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();
    expect(last()).toEqual({
      method: 'POST',
      path: '/panels',
      body: { kind: 'probe', location_id: null, title: 'Compare', settings: { value: '' } },
    });
  });

  test("lists the picked location's panels, and Add panel defaults to it", async () => {
    app.panels = [PROBE, IN_SHED];
    render(PanelEditor, { start: 'greenhouse' });
    expect(rows()).toEqual([expect.stringContaining('Probe one')]);
    await fireEvent.change(picker(), { target: { value: 'shed' } });
    expect(rows()).toEqual([expect.stringContaining('Shed probe')]);
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    expect((screen.getByLabelText('Location') as HTMLSelectElement).value).toBe('shed');
  });

  test('links to the picked location, and to / for Home page', async () => {
    render(PanelEditor, { start: null });
    expect(screen.getByRole('link', { name: 'View Home page' }).getAttribute('href')).toBe('/');
    await fireEvent.change(picker(), { target: { value: 'greenhouse' } });
    expect(screen.getByRole('link', { name: 'View Greenhouse' }).getAttribute('href')).toBe(
      '/locations/greenhouse',
    );
    await fireEvent.change(picker(), { target: { value: 'shed' } });
    expect(screen.getByRole('link', { name: 'View Shed' }).getAttribute('href')).toBe(
      '/locations/shed',
    );
  });

  test('is disabled while the form is open', async () => {
    app.panels = [PROBE];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Probe one' }));
    expect(picker().disabled).toBe(true);
    await fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(picker().disabled).toBe(false);
  });

  test('moves to Home page when the picked location is deleted', async () => {
    render(PanelEditor, { start: 'shed' });
    app.site = site([greenhouse]);
    await settle();
    expect(picker().value).toBe('');
    expect(screen.getByRole('link', { name: 'View Home page' })).toBeTruthy();
  });

  test('keeps Home page alone when the last location is deleted, and lists one added', async () => {
    render(PanelEditor, { start: 'greenhouse' });
    app.site = site([]);
    await settle();
    expect(screen.queryByText('No locations yet.')).toBeNull();
    expect([...picker().options].map((o) => o.value)).toEqual(['']);
    expect(picker().value).toBe('');
    app.site = site([shed]);
    await settle();
    expect([...picker().options].map((o) => o.value)).toEqual(['', 'shed']);
    expect(picker().value).toBe('');
  });
});

describe('focus on arrival', () => {
  test('moves to the heading when started on a known location, once', async () => {
    render(PanelEditor, { start: 'shed' });
    const heading = screen.getByRole('heading', { name: 'Edit panels' });
    expect(document.activeElement).toBe(heading);
    picker().focus();
    app.site = site([greenhouse, shed]);
    await settle();
    expect(document.activeElement).toBe(picker());
  });

  test('moves to the heading in config mode too', () => {
    app.site = site([greenhouse, shed], 'config');
    render(PanelEditor, { start: 'shed' });
    expect(document.activeElement).toBe(screen.getByRole('heading', { name: 'Edit panels' }));
  });

  test('stays put for an unknown or absent location', () => {
    const { unmount } = render(PanelEditor, { start: 'nowhere' });
    expect(document.activeElement).toBe(document.body);
    unmount();
    render(PanelEditor, { start: null });
    expect(document.activeElement).toBe(document.body);
  });
});

describe('with nothing to edit', () => {
  test('in config mode, says where panels are set and offers nothing', () => {
    app.site = site([greenhouse], 'config');
    app.panels = [PROBE];
    render(PanelEditor, { start: 'greenhouse' });
    expect(
      screen.getByText(
        'Panels are set in config/sensable.yaml until device settings are managed in Sensable.',
      ),
    ).toBeTruthy();
    expect(screen.queryByLabelText('Show panels of')).toBeNull();
    expect(screen.queryByRole('link')).toBeNull();
    expect(screen.queryByRole('list')).toBeNull();
    expect(screen.queryByRole('button')).toBeNull();
  });

  test('with no locations, edits the home panels', () => {
    app.site = site([]);
    app.panels = [HOME];
    render(PanelEditor, { start: null });
    expect(screen.queryByText('No locations yet.')).toBeNull();
    expect([...picker().options].map((o) => o.textContent)).toEqual(['Home page']);
    expect(screen.getByRole('link', { name: 'View Home page' })).toBeTruthy();
    expect(rows()).toEqual([expect.stringContaining('Home probe')]);
    expect(screen.getByRole('button', { name: 'Add panel' })).toBeTruthy();
  });
});

describe('the panel list', () => {
  test('marks an unavailable panel', () => {
    app.panels = [{ ...PROBE, available: false }];
    render(PanelEditor, { start: 'greenhouse' });
    const row = screen.getByRole('listitem');
    expect(row.textContent!.replace(/\s+/g, ' ')).toContain('Probe one (unavailable)');
  });
});

describe('editing a panel', () => {
  test("fills the kind's fields from the panel and sends what the kind writes", async () => {
    app.panels = [PROBE];
    render(PanelEditor, { start: 'greenhouse' });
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

  test('saved into another location, the select follows it and focus goes to its Edit', async () => {
    app.panels = [PROBE];
    vi.spyOn(app, 'reloadSite').mockImplementation(async () => {
      app.panels = [{ ...PROBE, location_id: 'shed' }];
    });
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Probe one' }));
    await fireEvent.change(screen.getByLabelText('Location'), { target: { value: 'shed' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last().body).toMatchObject({ location_id: 'shed' });
    expect(picker().value).toBe('shed');
    expect(screen.getByRole('status').textContent).toBe('Saved Probe one on Shed.');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Edit Probe one' }));
  });

  test('saved onto the home page, says so, and the select and focus follow it', async () => {
    app.panels = [PROBE];
    vi.spyOn(app, 'reloadSite').mockImplementation(async () => {
      app.panels = [{ ...PROBE, location_id: null }];
    });
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Probe one' }));
    await fireEvent.change(screen.getByLabelText('Location'), { target: { value: '' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last().body).toMatchObject({ location_id: null });
    expect(picker().value).toBe('');
    expect(screen.getByRole('status').textContent).toBe('Saved Probe one on Home page.');
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Edit Probe one' }));
  });

  test("a home panel's form starts on no location", async () => {
    app.panels = [HOME];
    render(PanelEditor, { start: null });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Home probe' }));
    expect((screen.getByLabelText('Location') as HTMLSelectElement).value).toBe('');
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();
    expect(last().body).toMatchObject({ location_id: null });
  });
});

describe('ordering home panels', () => {
  test('sends the home page order', async () => {
    app.panels = [HOME, { ...HOME, id: 'h2', title: 'Second home' }];
    render(PanelEditor, { start: null });
    await fireEvent.click(screen.getByRole('button', { name: 'Move Second home up' }));
    await settle();
    expect(last()).toEqual({ method: 'PUT', path: '/panel-order', body: { ids: ['h2', 'h1'] } });
  });
});

describe('adding a panel', () => {
  test('offers the installed kinds, the first by default, and sends its kind', async () => {
    render(PanelEditor, { start: 'greenhouse' });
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
    render(PanelEditor, { start: 'greenhouse' });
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
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Climate' } });
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();
    expect(screen.getByRole('alert').textContent).toContain('at most two units');
  });

  test('with no kind installed, hides Add panel and says so', () => {
    for (const k of Object.keys(kinds)) delete kinds[k];
    app.panels = [GONE];
    render(PanelEditor, { start: 'greenhouse' });
    expect(screen.queryByRole('button', { name: 'Add panel' })).toBeNull();
    expect(screen.getByText('No panel kind is installed.')).toBeTruthy();
  });
});

describe('a panel of a kind not installed', () => {
  test('offers only Remove and reorder', async () => {
    app.panels = [PROBE, GONE];
    render(PanelEditor, { start: 'greenhouse' });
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
