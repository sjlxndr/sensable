// SPDX-License-Identifier: Apache-2.0
import type uPlot from 'uplot';
import { describe, expect, test } from 'vitest';
import { windowRange } from './chart';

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
