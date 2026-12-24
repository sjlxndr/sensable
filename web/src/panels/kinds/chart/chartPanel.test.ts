// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import {
  align,
  chartDevices,
  COLOR_NAMES,
  DASH,
  lineStyle,
  lineValueAt,
  PALETTE,
  shadeStyle,
  shadeText,
  writeSettings,
} from './chartPanel';
import type { ChartSeries, ChartSettings } from './types';

const series = (
  property: string,
  unit: string | null,
  items: [string, number | null][],
): ChartSeries => ({
  device_id: '0x1',
  property,
  label: property,
  color: null,
  unit,
  axis: 'left',
  resolution: 'raw',
  items: items.map(([ts, value]) => ({ ts, value })),
});

const s = (iso: string) => Date.parse(iso) / 1000;

describe('lineStyle', () => {
  test('with no color chosen, gives each line its own color, then repeats the palette dashed', () => {
    const colors = Array<number | null>(2 * PALETTE).fill(null);
    colors.forEach((_, i) =>
      expect(lineStyle(colors, i)).toEqual({
        color: `--chart-${(i % PALETTE) + 1}`,
        dash: i >= PALETTE ? DASH : null,
      }),
    );
  });

  test("draws a chosen color, and the position's color for a line without one", () => {
    const colors = [6, null, 3];
    expect(lineStyle(colors, 0)).toEqual({ color: '--chart-6', dash: null });
    expect(lineStyle(colors, 1)).toEqual({ color: '--chart-2', dash: null });
    expect(lineStyle(colors, 2)).toEqual({ color: '--chart-3', dash: null });
  });

  test('names each palette color', () => {
    expect(COLOR_NAMES).toHaveLength(PALETTE);
  });

  test('dashes a line whose color an earlier line has', () => {
    expect(lineStyle([2, null], 1)).toEqual({ color: '--chart-2', dash: DASH });
    expect(lineStyle([null, 1], 0)).toEqual({ color: '--chart-1', dash: null });
    expect(lineStyle([null, 1], 1)).toEqual({ color: '--chart-1', dash: DASH });
  });
});

describe('shadeStyle', () => {
  test('gives the first shade entries different fills', () => {
    expect(shadeStyle(0).fill).not.toBe(shadeStyle(1).fill);
    expect(shadeStyle(0).bar).not.toBe(shadeStyle(1).bar);
  });
});

describe('shadeText', () => {
  test('names the appliance running', () => {
    expect(shadeText('Heater')).toBe('Shaded: Heater running');
  });
});

describe('align', () => {
  test('puts every line on the union of their times', () => {
    const a = series('temperature', '°C', [
      ['2026-11-29T10:00:00Z', 10],
      ['2026-11-29T10:10:00Z', 11],
    ]);
    const b = series('power', 'W', [
      ['2026-11-29T10:05:00Z', 60],
      ['2026-11-29T10:10:00Z', 0],
    ]);
    const [xs, ya, yb] = align([a, b], 'celsius');
    expect(xs).toEqual([
      s('2026-11-29T10:00:00Z'),
      s('2026-11-29T10:05:00Z'),
      s('2026-11-29T10:10:00Z'),
    ]);
    expect(ya).toEqual([10, undefined, 11]);
    expect(yb).toEqual([undefined, 60, 0]);
  });

  test('keeps a missing value as a gap, apart from a time the line has no point at', () => {
    const a = series('temperature', '°C', [
      ['2026-11-29T10:00:00Z', null],
      ['2026-11-29T10:10:00Z', 11],
    ]);
    const b = series('humidity', '%', [['2026-11-29T10:05:00Z', 50]]);
    const [, ya] = align([a, b], 'celsius');
    expect(ya).toEqual([null, undefined, 11]);
  });

  test("draws temperatures in the viewer's unit and leaves other units alone", () => {
    const a = series('temperature', '°C', [['2026-11-29T10:00:00Z', 10]]);
    const b = series('humidity', '%', [['2026-11-29T10:00:00Z', 50]]);
    expect(align([a, b], 'fahrenheit').slice(1)).toEqual([[50], [50]]);
  });

  test('is empty with no points', () => {
    expect(align([series('temperature', '°C', [])], 'celsius')).toEqual([[], []]);
  });
});

describe('writeSettings', () => {
  test('sends every line and shade entry back as held, unavailable ones included', () => {
    const st: ChartSettings = {
      lines: [
        { device: '0x1', property: 'temperature', label: null, color: null, available: true },
        { device: '0x2', property: 'temperature', label: 'Outdoors', color: 4, available: false },
        { device: '0x1', property: 'humidity', label: null, color: 8, available: true },
      ],
      shade: [
        { device: '0x3', name: 'Heater', available: true },
        { device: 'gone_plug', name: null, available: false },
      ],
    };
    expect(writeSettings(st)).toEqual({
      lines: [
        { device: '0x1', property: 'temperature' },
        { device: '0x2', property: 'temperature', label: 'Outdoors', color: 4 },
        { device: '0x1', property: 'humidity', color: 8 },
      ],
      shade: ['0x3', 'gone_plug'],
    });
  });
});

describe('chartDevices', () => {
  test("lists the devices of a panel's available lines and shade entries", () => {
    const st: ChartSettings = {
      lines: [
        { device: '0x1', property: 'temperature', label: null, color: null, available: true },
        { device: '0x1', property: 'humidity', label: null, color: null, available: true },
        { device: '0x2', property: 'temperature', label: null, color: null, available: false },
      ],
      shade: [
        { device: '0x3', name: 'Heater', available: true },
        { device: '0x4', name: null, available: false },
      ],
    };
    expect([...chartDevices(st)].sort()).toEqual(['0x1', '0x3']);
  });
});

// docs/specs/chart-panel-readout.md, Behavior 3 and criterion 5
describe('lineValueAt', () => {
  const xs = [0, 10, 20, 30, 40];
  const ys = [10, undefined, 30, null, 50];

  test('interpolates between the points either side, past times the line has no point at', () => {
    expect(lineValueAt(xs, ys, 5, 0)).toBe(15);
    expect(lineValueAt(xs, ys, 15, 0)).toBe(25);
  });

  test('is the value at a point', () => {
    expect(lineValueAt(xs, ys, 20, 0)).toBe(30);
    expect(lineValueAt(xs, ys, 40, 0)).toBe(50);
  });

  test("past either end, is the end point's value within the slack, else null", () => {
    expect(lineValueAt(xs, ys, -3, 4)).toBe(10);
    expect(lineValueAt(xs, ys, -5, 4)).toBeNull();
    expect(lineValueAt(xs, ys, 43, 4)).toBe(50);
    expect(lineValueAt(xs, ys, 45, 4)).toBeNull();
    const lone = [undefined, 5, undefined, undefined, undefined];
    expect(lineValueAt(xs, lone, 12, 4)).toBe(5);
    expect(lineValueAt(xs, lone, 15, 4)).toBeNull();
  });

  test("beside a gap, is the value of the point on the gap's other side within the slack, else null", () => {
    expect(lineValueAt(xs, ys, 23, 4)).toBe(30);
    expect(lineValueAt(xs, ys, 25, 4)).toBeNull();
    expect(lineValueAt(xs, ys, 37, 4)).toBe(50);
    expect(lineValueAt(xs, ys, 30, 4)).toBeNull();
  });
});
