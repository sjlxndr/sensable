// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import PanelEditor from '../../../components/PanelEditor.svelte';
import { ApiError } from '../../../lib/api';
import { app } from '../../../lib/state.svelte';
import type { Designation, Device, Location, Panel, Property, Site } from '../../../lib/types';

// jsdom has no canvas: uPlot, which the registry's chart kind imports, is replaced by a stand-in.
vi.mock('uplot', () => ({ default: class {} }));

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
const refuse = vi.hoisted(() => ({ next: null as Error | null }));
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  send: (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body });
    const e = refuse.next;
    refuse.next = null;
    return e ? Promise.reject(e) : Promise.resolve({ id: 'temps' });
  },
}));

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  unit,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
});

// The chart reads only a designation's name, whatever its type.
const heater: Designation = { kind: 'probe_type', name: 'Heater' };
const fan: Designation = { kind: 'probe_type', name: 'Fan' };

const dev = (
  id: string,
  label: string,
  properties: Property[],
  designation: Designation | null = null,
): Device => ({
  id,
  transport: 'probe',
  friendly_name: id,
  label,
  location: null,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog: true,
  availability: null,
  last_seen: null,
  properties,
  state: {},
  stale_after: null,
  designation,
  card_properties: null,
  stored_label: null,
  firmware: null,
});

const greenhouse: Location = { id: 'greenhouse', name: 'Greenhouse', parent: null };

const PANEL: Panel = {
  kind: 'chart',
  id: 'temps',
  location_id: 'greenhouse',
  title: 'Temperatures',
  available: true,
  placed: true,
  installed: true,
  settings: {
    lines: [
      { device: '0xth', property: 'temperature', label: null, color: 6, available: true },
      {
        device: '0xhidden',
        property: 'temperature',
        label: 'Outdoors',
        color: 4,
        available: false,
      },
    ],
    shade: [
      { device: '0xplug', name: 'Heater', available: true },
      { device: '0xgone', name: null, available: false },
    ],
  },
};

const settle = () => new Promise((done) => setTimeout(done));
const form = () => screen.getByRole('form');
const last = () => sent.at(-1)!;

beforeEach(() => {
  sent.length = 0;
  refuse.next = null;
  app.site = {
    locations: [greenhouse],
    device_settings_source: 'database',
  } as unknown as Site;
  app.devices = {
    '0xth': dev('0xth', 'Greenhouse sensor', [
      prop('temperature', 'numeric', '°C'),
      prop('humidity', 'numeric', '%'),
    ]),
    '0xplug': dev(
      '0xplug',
      'Heater outlet',
      [prop('state', 'binary'), prop('power', 'numeric', 'W')],
      heater,
    ),
    '0xfan': dev('0xfan', 'Fan switch', [prop('state', 'binary')], fan),
  };
  vi.spyOn(app, 'reloadSite').mockResolvedValue();
});

describe('editing a chart panel', () => {
  test('shows unavailable entries and sends them back unchanged', async () => {
    app.panels = [PANEL];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
    const f = form();
    const text = f.textContent!.replace(/\s+/g, ' ');
    expect(text).toContain('0xhidden temperature "Outdoors" (unavailable)');
    expect(text).toContain('0xgone (unavailable)');

    await fireEvent.click(within(f).getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last()).toEqual({
      method: 'PUT',
      path: '/panels/temps',
      body: {
        location_id: 'greenhouse',
        title: 'Temperatures',
        settings: {
          lines: [
            { device: '0xth', property: 'temperature', color: 6 },
            { device: '0xhidden', property: 'temperature', label: 'Outdoors', color: 4 },
          ],
          shade: ['0xplug', '0xgone'],
        },
      },
    });
  });

  test('removes an unavailable line and an unavailable shade entry', async () => {
    app.panels = [PANEL];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Remove line 2' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Remove shaded 0xgone' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    const body = last().body as { settings: unknown };
    expect(body.settings).toEqual({
      lines: [{ device: '0xth', property: 'temperature', color: 6 }],
      shade: ['0xplug'],
    });
  });

  // docs/specs/designation-kinds.md, Behavior 16: more than plugs carry one now.
  test('with no device carrying a designation, says where to give one', async () => {
    app.devices = { '0xth': { ...app.devices['0xth']!, designation: null } };
    app.panels = [{ ...PANEL, settings: { ...PANEL.settings, shade: [] } }];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
    expect(
      screen.getByText("No device carries a designation. Give one on a device's page."),
    ).toBeTruthy();
  });

  test('offers only devices that carry a designation to shade', async () => {
    app.panels = [PANEL];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
    const shade = screen.getByRole('group', { name: 'Shade while running' });
    const boxes = within(shade).getAllByRole('checkbox') as HTMLInputElement[];
    expect(boxes.map((b) => b.labels?.[0]?.textContent?.trim())).toEqual([
      'Fan (Fan switch)',
      'Heater (Heater outlet)',
    ]);
    expect(boxes.map((b) => b.checked)).toEqual([false, true]);
  });
});

describe("a chart line's color", () => {
  const edit = async () => {
    app.panels = [PANEL];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
  };
  const list = () => screen.getByLabelText('Line 1 color') as HTMLSelectElement;
  const swatch = () => document.querySelector<HTMLElement>('#line-row-0 .line-swatch');
  const save = async () => {
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();
  };
  const lines = () => (last().body as { settings: { lines: unknown[] } }).settings.lines;

  test('offers Automatic and the palette by name, and shows the stored color', async () => {
    await edit();
    expect([...list().options].map((o) => o.textContent!.trim())).toEqual([
      'Automatic',
      'Green',
      'Blue',
      'Orange',
      'Purple',
      'Gold',
      'Pink',
      'Brown',
      'Teal',
    ]);
    expect(list().value).toBe('6');
    expect(swatch()!.getAttribute('aria-hidden')).toBe('true');
    expect(swatch()!.style.background).toBe('var(--chart-6)');
  });

  test('sends the chosen color, and none for Automatic', async () => {
    await edit();
    await fireEvent.change(list(), { target: { value: '2' } });
    expect(swatch()!.style.background).toBe('var(--chart-2)');
    await save();
    expect(lines()[0]).toEqual({ device: '0xth', property: 'temperature', color: 2 });

    await fireEvent.click(screen.getByRole('button', { name: 'Edit Temperatures' }));
    await fireEvent.change(list(), { target: { value: '' } });
    expect(swatch()).toBeNull();
    await save();
    expect(lines()[0]).toEqual({ device: '0xth', property: 'temperature' });
  });

  test('a new line starts on Automatic', async () => {
    app.panels = [];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    expect(list().value).toBe('');
    expect(swatch()).toBeNull();
  });

  test('a held line has no list and keeps its color', async () => {
    await edit();
    expect(screen.queryByLabelText('Line 2 color')).toBeNull();
    await save();
    expect(lines()[1]).toEqual({
      device: '0xhidden',
      property: 'temperature',
      label: 'Outdoors',
      color: 4,
    });
  });

  test('announces a refused color', async () => {
    refuse.next = new ApiError(
      422,
      'settings.lines.0.color: Input should be less than or equal to 8',
    );
    await edit();
    await save();
    expect(screen.getByRole('alert').textContent).toContain('settings.lines.0.color');
  });
});

describe('adding a chart panel', () => {
  test('sends the kind, the lines with their labels and the shaded appliances', async () => {
    app.panels = [];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    expect((screen.getByLabelText('Kind') as HTMLSelectElement).value).toBe('chart');
    await fireEvent.input(screen.getByLabelText('Title'), { target: { value: 'Climate' } });
    expect((screen.getByLabelText('Line 1 device') as HTMLSelectElement).value).toBe('0xth');
    expect((screen.getByLabelText('Line 1 property') as HTMLSelectElement).value).toBe(
      'temperature',
    );

    await fireEvent.click(screen.getByRole('button', { name: 'Add line' }));
    expect(document.activeElement).toBe(screen.getByLabelText('Line 2 device'));
    await fireEvent.change(screen.getByLabelText('Line 2 property'), {
      target: { value: 'humidity' },
    });
    await fireEvent.input(screen.getByLabelText('Line 2 label'), { target: { value: 'Damp' } });
    await fireEvent.click(screen.getByLabelText('Fan (Fan switch)'));
    await fireEvent.click(screen.getByRole('button', { name: 'Save panel' }));
    await settle();

    expect(last()).toEqual({
      method: 'POST',
      path: '/panels',
      body: {
        kind: 'chart',
        location_id: 'greenhouse',
        title: 'Climate',
        settings: {
          lines: [
            { device: '0xth', property: 'temperature' },
            { device: '0xth', property: 'humidity', label: 'Damp' },
          ],
          shade: ['0xfan'],
        },
      },
    });
  });

  test('a new device gets its first numeric property when it lacks the one chosen', async () => {
    app.panels = [];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    await fireEvent.change(screen.getByLabelText('Line 1 device'), { target: { value: '0xplug' } });
    expect((screen.getByLabelText('Line 1 property') as HTMLSelectElement).value).toBe('power');
  });

  test('removing a line moves focus to the next line, or to Add line', async () => {
    app.panels = [];
    render(PanelEditor, { start: 'greenhouse' });
    await fireEvent.click(screen.getByRole('button', { name: 'Add panel' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Add line' }));
    await fireEvent.click(screen.getByRole('button', { name: 'Remove line 1' }));
    expect(document.activeElement).toBe(screen.getByLabelText('Line 1 device'));
    await fireEvent.click(screen.getByRole('button', { name: 'Remove line 1' }));
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Add line' }));
  });
});
