// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import type { ShownPanel } from '../../../lib/locationPanels';
import { dateTime } from '../../../lib/format';
import { app } from '../../../lib/state.svelte';
import { testMe } from '../../../testing/me';
import ChartPanel from './Full.svelte';
import type { ChartData } from './types';

// jsdom has no canvas: uPlot is replaced by a stand-in that draws nothing.
vi.mock('uplot', () => {
  type Hook = (u: FakePlot, ...args: unknown[]) => void;
  class FakePlot {
    static tzDate = (d: Date) => d;
    /** How many plots have been made: each draw makes one, reading the colors as it does. */
    static made = 0;
    /** The options of the latest plot made. */
    static opts: { series: { dash?: number[]; scale?: string }[] } | null = null;
    /** The latest plot made. */
    static last: FakePlot | null = null;
    opts: { hooks: Record<string, Hook[]> };
    series: { dash?: number[]; scale?: string }[];
    cursor: { left: number; top: number; idx: number | null; idxs: (number | null)[] | null } = {
      left: -10,
      top: -10,
      idx: null,
      idxs: null,
    };
    /** Each `setCursor` call's argument. */
    moves: { left: number; top: number }[] = [];
    constructor(opts: {
      series: { dash?: number[]; scale?: string }[];
      hooks: Record<string, Hook[]>;
    }) {
      FakePlot.made++;
      FakePlot.opts = opts;
      FakePlot.last = this;
      this.opts = opts;
      this.series = opts.series;
    }
    /** As uPlot: a position off the plot clears the cursor, and the hook hears of it. */
    setCursor(pos: { left: number; top: number }): void {
      this.moves.push(pos);
      this.cursor = { ...pos, idx: null, idxs: null };
      for (const f of this.opts.hooks.setCursor ?? []) f(this);
    }
    posToVal(v: number): number {
      return v;
    }
    /** Identity on the left scale; the right scale is offset, so a test sees which is used. */
    valToPos(v: number, scale: string): number {
      return scale === 'right' ? v + 1000 : v;
    }
    /** Each `syncRect` call's argument. */
    syncs: (boolean | undefined)[] = [];
    syncRect(defer?: boolean): void {
      this.syncs.push(defer);
    }
    setData(): void {}
    setSize(): void {}
    redraw(): void {}
    destroy(): void {}
  }
  return { default: FakePlot };
});

const requests = vi.hoisted(() => [] as string[]);
const answer = vi.hoisted(() => ({ fail: false, data: null as unknown }));
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  get: (path: string) => {
    requests.push(path);
    return answer.fail
      ? Promise.reject(new Error('network error'))
      : Promise.resolve(answer.data ?? DATA);
  },
}));

class NoResize {
  observe(): void {}
  disconnect(): void {}
}

const DATA: ChartData = {
  panel_id: 'temps',
  from: '2026-11-28T10:00:00Z',
  to: '2026-11-29T10:00:00Z',
  lines: [
    {
      device_id: '0xth',
      property: 'temperature',
      label: 'Greenhouse sensor',
      color: 2,
      unit: '°C',
      axis: 'left',
      resolution: 'raw',
      items: [{ ts: '2026-11-29T09:00:00Z', value: 10 }],
    },
    {
      device_id: '0xth',
      property: 'humidity',
      label: 'Greenhouse sensor humidity',
      color: null,
      unit: '%',
      axis: 'right',
      resolution: 'raw',
      items: [{ ts: '2026-11-29T09:00:00Z', value: 80 }],
    },
  ],
  shade: [
    {
      device_id: '0xplug',
      name: 'Heater',
      intervals: [{ start: '2026-11-29T08:00:00Z', end: '2026-11-29T08:30:00Z', ongoing: false }],
    },
  ],
};

const PANEL: ShownPanel = {
  kind: 'chart',
  id: 'temps',
  location_id: 'greenhouse',
  title: 'Greenhouse temperatures',
  available: true,
  placed: true,
  installed: true,
  settings: {
    lines: [
      { device: '0xth', property: 'temperature', label: null, color: null, available: true },
      { device: '0xth', property: 'humidity', label: null, color: null, available: true },
      { device: '0xout', property: 'temperature', label: null, color: null, available: false },
    ],
    shade: [{ device: '0xplug', name: 'Heater', available: true }],
  },
};

const settle = () => vi.advanceTimersByTimeAsync(0);
const charts = () => requests.filter((r) => r.startsWith('/panels/temps/chart?'));

function event(device: string): void {
  app.lastEvent = { device, ts: new Date().toISOString(), state: { temperature: 11 } };
  app.tick++;
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date'] });
  vi.setSystemTime(new Date('2026-11-29T10:00:00Z'));
  vi.stubGlobal('ResizeObserver', NoResize);
  requests.length = 0;
  answer.fail = false;
  answer.data = null;
  app.lastEvent = null;
  app.me = null;
  app.panels = [PANEL];
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('the chart panel', () => {
  test('redraws when the color scheme changes (issue #97)', async () => {
    const plots = (await import('uplot')).default as unknown as { made: number };
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const before = plots.made;
    expect(before).toBeGreaterThan(0);
    app.scheme++;
    await settle();
    expect(plots.made).toBe(before + 1);
    expect(charts()).toHaveLength(1);
  });

  test('titles itself with an h2, or with an h3 at level 3', async () => {
    const { unmount } = render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    expect(screen.getByRole('heading', { name: 'Greenhouse temperatures' }).tagName).toBe('H2');
    unmount();
    render(ChartPanel, { panel: PANEL, hours: 24, level: 3 });
    await settle();
    expect(screen.getByRole('heading', { name: 'Greenhouse temperatures' }).tagName).toBe('H3');
  });

  test('loads its chart once over the time range', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    expect(charts()).toEqual([
      '/panels/temps/chart?from=2026-11-28T10:00:00.000Z&to=2026-11-29T10:00:00.000Z',
    ]);
    expect(requests.some((r) => r.includes('/readings'))).toBe(false);
  });

  test('is a figure whose caption names each line with its unit and each shaded appliance', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const fig = screen.getByRole('figure', { name: /Greenhouse temperatures/ });
    const caption = fig.querySelector('figcaption')!.textContent!.replace(/\s+/g, ' ');
    expect(caption).toContain('Greenhouse sensor (°C)');
    expect(caption).toContain('Greenhouse sensor humidity (%)');
    expect(caption).toContain('Shaded: Heater running');
  });

  test('keys each line in its chosen color, dashed where an earlier line has it', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const keys = [...document.querySelectorAll('.legend svg.key line')];
    expect(keys.map((k) => k.getAttribute('stroke'))).toEqual(['var(--chart-2)', 'var(--chart-2)']);
    expect(keys.map((k) => k.getAttribute('stroke-dasharray'))).toEqual([null, '8 5']);
    const plots = (await import('uplot')).default as unknown as {
      opts: { series: { dash?: number[] }[] };
    };
    expect(plots.opts.series.slice(1).map((x) => x.dash ?? null)).toEqual([null, [8, 5]]);
  });

  test('says in text what it draws: the latest reading and the running periods', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const alt = screen.getByRole('figure').querySelector('.sr-only')!.textContent!;
    const text = alt.replace(/\s+/g, ' ');
    expect(text).toMatch(/Greenhouse sensor: latest 10 °C at .*\d/);
    expect(text).toMatch(/Greenhouse sensor humidity: latest 80 % at /);
    expect(text).toMatch(/Heater: running from .+ to .+/);
    expect(text).not.toMatch(/minimum|maximum|time|in all/);
  });

  // docs/specs/user-prefs.md, rule 7
  test.each([
    ['24h', /\d:\d\d(?! ?[AP]M)/i, /[AP]M/i],
    ['12h', /\d:\d\d ?[AP]M/i, /\b(1[3-9]|2\d):\d\d/],
  ] as const)('writes its times on the %s clock', async (clock, has, hasNot) => {
    app.me = testMe([], { display: { clock } });
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const text = screen.getByRole('figure').querySelector('.sr-only')!.textContent!;
    for (const part of text.split(/latest|running/).slice(1)) {
      expect(part).toMatch(has);
      expect(part).not.toMatch(hasNot);
    }
  });

  test("names temperatures in the viewer's unit", async () => {
    app.me = testMe([], { units: 'fahrenheit' });
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const caption = screen.getByRole('figure').querySelector('figcaption')!.textContent!;
    expect(caption).toContain('Greenhouse sensor (°F)');
  });

  test('reloads on readings from its devices at most every 30 seconds', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    event('0xth');
    await vi.advanceTimersByTimeAsync(29_000);
    expect(charts()).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(charts()).toHaveLength(2);

    event('0xplug');
    await vi.advanceTimersByTimeAsync(10_000);
    event('0xth');
    await vi.advanceTimersByTimeAsync(19_000);
    expect(charts()).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1_000);
    expect(charts()).toHaveLength(3);

    event('0xother');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(charts()).toHaveLength(3);

    event('0xth');
    await settle();
    expect(charts()).toHaveLength(4);
  });

  test('does not reload on readings from an unavailable line', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    event('0xout');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(charts()).toHaveLength(1);
  });

  test('reloads when the panel list is reloaded and on reconnect', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    app.panels = [{ ...PANEL }];
    await settle();
    expect(charts()).toHaveLength(2);
    app.resyncs++;
    await settle();
    expect(charts()).toHaveLength(3);
  });

  test('reloads over a new time range', async () => {
    const { rerender } = render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    await rerender({ panel: PANEL, hours: 24 * 7 });
    await settle();
    expect(charts().at(-1)).toBe(
      '/panels/temps/chart?from=2026-11-22T10:00:00.000Z&to=2026-11-29T10:00:00.000Z',
    );
  });

  test('says when the chart could not load', async () => {
    answer.fail = true;
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    expect(screen.getByText(/Could not load the chart: network error/)).toBeTruthy();
  });
});

// docs/specs/chart-panel-readout.md
describe('the readout under the reticle', () => {
  interface Plot {
    cursor: { left: number; top: number; idx: number | null; idxs: (number | null)[] | null };
    moves: { left: number; top: number }[];
    syncs: (boolean | undefined)[];
    opts: {
      hooks: Record<string, ((u: unknown, ...a: unknown[]) => void)[]>;
      cursor: {
        hover: { prox: number };
        focus: { prox: number; dist: (...a: unknown[]) => number };
        bind: { mouseleave: (...a: unknown[]) => unknown };
      };
      focus: { alpha: number };
    };
  }
  type Plots = { made: number; last: Plot };
  const plots = async () => (await import('uplot')).default as unknown as Plots;

  const T0 = '2026-11-29T09:00:00Z';
  const T1 = '2026-11-29T09:30:00Z';
  // Aligned: times [T0, T1]; outside [12, null]; humidity [80, undefined]; spare [undefined, 5].
  const GAPPY: ChartData = {
    ...DATA,
    lines: [
      {
        ...DATA.lines[0]!,
        label: 'Outside',
        items: [
          { ts: T0, value: 12 },
          { ts: T1, value: null },
        ],
      },
      { ...DATA.lines[1]!, label: 'Humidity', resolution: 'hour', items: [{ ts: T0, value: 80 }] },
      {
        ...DATA.lines[0]!,
        property: 'dew_point',
        label: 'Spare',
        color: 3,
        items: [{ ts: T1, value: 5 }],
      },
    ],
  };

  /** Puts the reticle on the plot, as uPlot's cursor hooks report it. */
  async function point(idxs: (number | null)[], focus?: number | null): Promise<Plot> {
    const p = (await plots()).last;
    p.cursor = { left: 40, top: 40, idx: idxs[0]!, idxs };
    for (const f of p.opts.hooks.setCursor ?? []) f(p);
    if (focus !== undefined)
      for (const f of p.opts.hooks.setSeries ?? []) f(p, focus, { focus: true });
    await settle();
    return p;
  }

  const table = () => document.querySelector('table.readout');
  const rows = () =>
    [...document.querySelectorAll('table.readout tbody tr')].map((r) =>
      [...r.children].map((c) => c.textContent!.replace(/\s+/g, ' ').trim()),
    );
  const bold = () =>
    [...document.querySelectorAll('table.readout tbody tr')].map((r) =>
      r.classList.contains('focused'),
    );

  async function shown(): Promise<Plot> {
    answer.data = GAPPY;
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    return point([0, 0, 0, 1]);
  }

  test('is absent until the reticle is on the plot, and after the cursor is cleared', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    expect(table()).toBeNull();
    const p = await point([0, 0, 0]);
    expect(table()).not.toBeNull();
    p.cursor = { left: -10, top: -10, idx: null, idxs: null };
    for (const f of p.opts.hooks.setCursor ?? []) f(p);
    await settle();
    expect(table()).toBeNull();
  });

  test("shows each line's nearest point in caption order: label, time, value and unit", async () => {
    app.me = testMe([], { display: { clock: '24h' } });
    await shown();
    const tz = app.site?.timezone;
    expect(rows()).toEqual([
      ['Outside', dateTime(T0, tz, '24h'), '12 °C'],
      ['Humidity', `${dateTime(T0, tz, '24h')} (hourly average)`, '80 %'],
      ['Spare', dateTime(T1, tz, '24h'), '5 °C'],
    ]);
    expect(rows()[0]![1]).not.toMatch(/[AP]M/i);
    expect(document.querySelectorAll('table.readout th[scope="col"]')).toHaveLength(3);
  });

  test('shows — for a null value, and for the time too where a line has no point', async () => {
    await shown();
    await point([1, 1, null, 1]);
    expect(rows()[0]!.slice(1)).toEqual([dateTime(T1, app.site?.timezone, app.clock), '—']);
    expect(rows()[1]!.slice(1)).toEqual(['—', '—']);
  });

  test('bolds the focused line only, and none without one', async () => {
    await shown();
    expect(bold()).toEqual([false, false, false]);
    await point([0, 0, 0, 1], 2);
    expect(bold()).toEqual([false, true, false]);
    await point([0, 0, 0, 1], null);
    expect(bold()).toEqual([false, false, false]);
    expect(document.querySelectorAll('table.readout tr[aria-current]')).toHaveLength(0);
  });

  test('builds the plot to pick by time, focus within 16 px of the drawn line, and dim nothing', async () => {
    const p = await shown();
    const { cursor, focus } = p.opts;
    expect(cursor.hover.prox).toBeGreaterThanOrEqual(1e6);
    expect(Number.isFinite(cursor.hover.prox)).toBe(true);
    expect(cursor.focus.prox).toBe(16);
    expect(focus.alpha).toBe(1);
    expect(cursor.bind.mouseleave()).toBeNull();
    // posToVal and valToPos are identities in the stand-in, so the cursor's left is a time, the
    // slack is 16 seconds, and the distance is the line's value less the cursor's top.
    const t0 = Date.parse(T0) / 1000;
    const t1 = Date.parse(T1) / 1000;
    const at = (left: number, line: number) => {
      p.cursor = { ...p.cursor, left };
      return cursor.focus.dist(p, line, 0, 0, 2);
    };
    expect(at(t0, 1)).toBe(10);
    expect(at(t0 + 10, 1)).toBe(10);
    expect(at((t0 + t1) / 2, 1)).toBe(Infinity);
    expect(at(t0, 3)).toBe(Infinity);
    expect(at(t1, 3)).toBe(3);
    // Humidity is on the right axis.
    expect(at(t0, 2)).toBe(80 + 1000 - 2);
  });

  test('marks the focused row as current for assistive technology', async () => {
    await shown();
    await point([0, 0, 0, 1], 1);
    const current = document.querySelectorAll('table.readout tbody tr[aria-current="true"]');
    expect(current).toHaveLength(1);
    expect(current[0]!.textContent).toContain('Outside');
  });

  test("keeps a held plot's units when the viewer's unit changes", async () => {
    await shown();
    const before = (await plots()).made;
    app.me = testMe([], { units: 'fahrenheit' });
    await settle();
    expect((await plots()).made).toBe(before);
    expect(rows()[0]![2]).toBe('12 °C');
    await fireEvent.click(document.body);
    await settle();
    expect((await plots()).made).toBe(before + 1);
  });

  test("resyncs uPlot's idea of where the plot is on a pointer down in the card", async () => {
    const p = await shown();
    await fireEvent.pointerDown(table()!);
    expect(p.syncs).toEqual([true]);
  });

  test('hides a reticle that has no point under it, as on a plot with no data', async () => {
    render(ChartPanel, { panel: PANEL, hours: 24 });
    await settle();
    const p = (await plots()).last;
    p.cursor = { left: 40, top: 40, idx: null, idxs: null };
    for (const f of p.opts.hooks.setCursor ?? []) f(p);
    await settle();
    expect(table()).toBeNull();
    await fireEvent.click(document.body);
    expect(p.moves.at(-1)).toEqual({ left: -10, top: -10 });
  });

  test('gives shaded appliances no row', async () => {
    await shown();
    expect(rows().map((r) => r[0])).not.toContain('Heater');
    expect(rows()).toHaveLength(3);
  });

  test.each([
    [
      'a mouse pointer leaving the card',
      () => fireEvent.pointerLeave(screen.getByRole('figure'), { pointerType: 'mouse' }),
    ],
    ['a click outside the card', () => fireEvent.click(document.body)],
    ['the window losing focus', () => window.dispatchEvent(new Event('blur'))],
    [
      'the page going hidden',
      () => {
        Object.defineProperty(document, 'hidden', { value: true, configurable: true });
        document.dispatchEvent(new Event('visibilitychange'));
      },
    ],
  ])('hides with the reticle on %s', async (_name, act) => {
    const p = await shown();
    act();
    await settle();
    Object.defineProperty(document, 'hidden', { value: false, configurable: true });
    expect(p.moves.at(-1)).toEqual({ left: -10, top: -10 });
    expect(table()).toBeNull();
  });

  test.each([
    ['a click inside the card', () => fireEvent.click(table()!)],
    [
      'a touch pointer leaving the card',
      () => fireEvent.pointerLeave(screen.getByRole('figure'), { pointerType: 'touch' }),
    ],
  ])('stays on %s', async (_name, act) => {
    const p = await shown();
    await act();
    await settle();
    expect(p.moves).toEqual([]);
    expect(table()).not.toBeNull();
  });

  test('holds a reload while shown, then draws it once hidden', async () => {
    await shown();
    const before = (await plots()).made;
    app.resyncs++;
    await settle();
    expect(charts()).toHaveLength(2);
    expect((await plots()).made).toBe(before);
    expect(table()).not.toBeNull();
    await fireEvent.click(document.body);
    await settle();
    expect((await plots()).made).toBe(before + 1);
    expect(table()).toBeNull();
  });
});
