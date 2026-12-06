// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import type { ShownPanel } from '../../../lib/locationPanels';
import { app } from '../../../lib/state.svelte';
import { testMe } from '../../../testing/me';
import ChartPanel from './Full.svelte';
import type { ChartData } from './types';

// jsdom has no canvas: uPlot is replaced by a stand-in that draws nothing.
vi.mock('uplot', () => {
  class FakePlot {
    static tzDate = (d: Date) => d;
    /** How many plots have been made: each draw makes one, reading the colors as it does. */
    static made = 0;
    /** The options of the latest plot made. */
    static opts: { series: { dash?: number[] }[] } | null = null;
    constructor(opts: { series: { dash?: number[] }[] }) {
      FakePlot.made++;
      FakePlot.opts = opts;
    }
    setData(): void {}
    setSize(): void {}
    redraw(): void {}
    destroy(): void {}
  }
  return { default: FakePlot };
});

const requests = vi.hoisted(() => [] as string[]);
const answer = vi.hoisted(() => ({ fail: false }));
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  get: (path: string) => {
    requests.push(path);
    return answer.fail ? Promise.reject(new Error('network error')) : Promise.resolve(DATA);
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
