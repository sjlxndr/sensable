// SPDX-License-Identifier: Apache-2.0
import type uPlot from 'uplot';
import { describe, expect, test } from 'vitest';
import { axisLabels, chartDates, liveValue, windowRange } from './chart';
import type { Series } from './types';

const span: [number, number] = [1_000_000, 1_086_400];

// Calls the range function as uPlot 1.6 does: the data's first and last x, except with a single
// point on a time scale, where the maximum is x + round(86400 / ms), 86,400,000 seconds past it.
// windowRange ignores both and reads u.data, which uPlot sets before it ranges the scale; that
// ordering is checked only on a running stack.
function range(xs: number[]): uPlot.Range.MinMax {
  const u = { data: [xs] } as unknown as uPlot;
  const lo = xs[0] ?? null;
  const hi = xs.length === 1 ? xs[0]! + 86_400_000 : (xs.at(-1) ?? null);
  return windowRange(span)(u, lo as number, hi as number, 'x');
}

describe('windowRange', () => {
  test('is the window when the readings fall inside it', () => {
    expect(range([1_010_000, 1_050_000])).toEqual(span);
  });

  test('is the window with a single reading', () => {
    expect(range([1_050_000])).toEqual(span);
  });

  test('is the window with no readings', () => {
    expect(range([])).toEqual(span);
  });

  test('reaches a live reading appended after the window', () => {
    expect(range([1_050_000, 1_090_000])).toEqual([span[0], 1_090_000]);
  });
});

// Stored readings come back from the API as "...Z"; the event stream sends Python's isoformat,
// "...+00:00", for the same instant.
function raw(...ts: string[]): Series {
  const items = ts.map((t) => ({ ts: t, value: 1 }));
  return {
    device_id: 'd',
    property: 'power',
    unit: 'W',
    resolution: 'raw',
    from: '2026-01-01T00:00:00Z',
    to: '2026-01-02T00:00:00Z',
    items,
  };
}
const ev = (ts: string, state: Record<string, unknown>) => ({ ts, state });

describe('liveValue', () => {
  test('is the reading for an event after the last point', () => {
    expect(
      liveValue(
        raw('2026-01-01T00:00:00Z'),
        ev('2026-01-01T00:00:05+00:00', { power: 60 }),
        'power',
      ),
    ).toBe(60);
  });

  test('is the reading for an empty series', () => {
    expect(liveValue(raw(), ev('2026-01-01T00:00:05+00:00', { power: 60 }), 'power')).toBe(60);
  });

  test('maps ON and OFF to 1 and 0', () => {
    const s = raw();
    expect(liveValue(s, ev('2026-01-01T00:00:05+00:00', { state: 'ON' }), 'state')).toBe(1);
    expect(liveValue(s, ev('2026-01-01T00:00:05+00:00', { state: 'OFF' }), 'state')).toBe(0);
  });

  test('is null for an event already in the series, written differently', () => {
    expect(
      liveValue(
        raw('2026-01-01T00:00:05Z'),
        ev('2026-01-01T00:00:05+00:00', { power: 60 }),
        'power',
      ),
    ).toBeNull();
  });

  test('is null for an event from before the window, with no readings in it', () => {
    expect(liveValue(raw(), ev('2025-12-31T23:00:00+00:00', { power: 60 }), 'power')).toBeNull();
  });

  test('is the reading for an event at the window start', () => {
    expect(liveValue(raw(), ev('2026-01-01T00:00:00+00:00', { power: 60 }), 'power')).toBe(60);
  });

  test('is null for an event before the last point', () => {
    expect(
      liveValue(
        raw('2026-01-01T00:00:05Z'),
        ev('2026-01-01T00:00:01+00:00', { power: 60 }),
        'power',
      ),
    ).toBeNull();
  });

  test('is null without the property, or with a value that is not a number', () => {
    const s = raw();
    expect(liveValue(s, ev('2026-01-01T00:00:05+00:00', { voltage: 230 }), 'power')).toBeNull();
    expect(liveValue(s, ev('2026-01-01T00:00:05+00:00', { power: 'high' }), 'power')).toBeNull();
  });

  test('is null for an hourly series', () => {
    const s = { ...raw(), resolution: 'hour' as const };
    expect(liveValue(s, ev('2026-01-01T00:00:05+00:00', { power: 60 }), 'power')).toBeNull();
  });
});

describe('axisLabels', () => {
  test('tells apart ticks finer than the unit is usually shown', () => {
    const labels = axisLabels([9.5, 9.55, 9.6], 0.05);
    expect(new Set(labels).size).toBe(3);
  });

  test('gives every tick the decimals of the step', () => {
    expect(axisLabels([9.4, 9.6, 9.8, 10], 0.2)).toEqual(['9.4', '9.6', '9.8', '10.0']);
    expect(axisLabels([0.25, 0.5, 0.75], 0.25)).toEqual(['0.25', '0.50', '0.75']);
  });

  test('shows whole numbers for a whole step', () => {
    expect(axisLabels([20, 25, 30], 5)).toEqual(['20', '25', '30']);
  });
});

// docs/specs/user-prefs.md, rule 7: uPlot's own axis and legend templates, as `fmtDate` gets them.
describe('chartDates', () => {
  const at = new Date(2026, 0, 1, 15, 5);
  const AXIS = '{h}:{mm}{aa}';
  const LEGEND = '{YYYY}-{MM}-{DD} {h}:{mm}{aa}';

  test('gives 24-hour stamps for 24h, in a 12-hour locale', () => {
    const f = chartDates('24h', 'en-US');
    expect(f(AXIS)(at)).toBe('15:05');
    expect(f(LEGEND)(at)).toBe('2026-01-01 15:05');
  });

  test('gives 12-hour stamps for 12h, in a 24-hour locale', () => {
    const f = chartDates('12h', 'en-GB');
    expect(f(AXIS)(at)).toBe('3:05pm');
    expect(f(LEGEND)(at)).toBe('2026-01-01 3:05pm');
  });

  test("follows the locale's clock for no choice", () => {
    expect(chartDates(null, 'en-US')(AXIS)(at)).toBe('3:05pm');
    expect(chartDates(null, 'en-GB')(AXIS)(at)).toBe('15:05');
  });

  test("writes uPlot's hour-only tick with minutes on a 24-hour clock", () => {
    const top = new Date(2026, 0, 1, 15, 0);
    expect(chartDates('24h', 'en-US')('{h}{aa}')(top)).toBe('15:00');
    expect(chartDates('12h', 'en-GB')('{h}{aa}')(top)).toBe('3pm');
  });

  test('leaves a template with no hour alone', () => {
    expect(chartDates('24h', 'en-US')('{M}/{D}')(at)).toBe('1/1');
  });
});
