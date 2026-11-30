// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import {
  align,
  chartDevices,
  lineStyle,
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
  unit,
  axis: 'left',
  resolution: 'raw',
  items: items.map(([ts, value]) => ({ ts, value })),
});

const s = (iso: string) => Date.parse(iso) / 1000;

describe('lineStyle', () => {
  test('gives each line its own color, then repeats the palette dashed', () => {
    const first = Array.from({ length: PALETTE }, (_, i) => lineStyle(i));
    expect(new Set(first.map((x) => x.color)).size).toBe(PALETTE);
    expect(first.every((x) => x.dash === null)).toBe(true);
    expect(lineStyle(PALETTE).color).toBe(lineStyle(0).color);
    expect(lineStyle(PALETTE).dash).not.toBeNull();
    expect(lineStyle(2 * PALETTE - 1).color).toBe(lineStyle(PALETTE - 1).color);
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
        { device: '0x1', property: 'temperature', label: null, available: true },
        { device: '0x2', property: 'temperature', label: 'Outdoors', available: false },
      ],
      shade: [
        { device: '0x3', name: 'Heater', available: true },
        { device: 'gone_plug', name: null, available: false },
      ],
    };
    expect(writeSettings(st)).toEqual({
      lines: [
        { device: '0x1', property: 'temperature' },
        { device: '0x2', property: 'temperature', label: 'Outdoors' },
      ],
      shade: ['0x3', 'gone_plug'],
    });
  });
});

describe('chartDevices', () => {
  test("lists the devices of a panel's available lines and shade entries", () => {
    const st: ChartSettings = {
      lines: [
        { device: '0x1', property: 'temperature', label: null, available: true },
        { device: '0x1', property: 'humidity', label: null, available: true },
        { device: '0x2', property: 'temperature', label: null, available: false },
      ],
      shade: [
        { device: '0x3', name: 'Heater', available: true },
        { device: '0x4', name: null, available: false },
      ],
    };
    expect([...chartDevices(st)].sort()).toEqual(['0x1', '0x3']);
  });
});
