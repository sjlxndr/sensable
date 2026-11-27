// SPDX-License-Identifier: Apache-2.0
import type uPlot from 'uplot';

/**
 * x range for a chart drawn over a whole requested window, `span` in epoch seconds. It reaches
 * past the window's end only for a live reading appended after it. uPlot's own maximum is not
 * used: for a single point on a time scale it is 86,400,000 seconds past that point (uPlot 1.6,
 * default `ms`).
 */
export function windowRange(span: [number, number]): uPlot.Range.Function {
  return (u) => {
    const last = u.data[0].at(-1);
    return [span[0], last === undefined ? span[1] : Math.max(span[1], last)];
  };
}
