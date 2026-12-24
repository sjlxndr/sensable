// SPDX-License-Identifier: Apache-2.0
// Drawing and writing a chart panel (docs/specs/chart-panel.md).
import { convert, type TempUnit } from '../../../lib/format';
import type { ChartSeries, ChartSettings } from './types';

/** Line colors: `--chart-1` to `--chart-8` in chart.css, and `Color` in the API's models.py. */
export const PALETTE = 8;
/** Shade fills before they repeat: `--chart-shade-1` and `--chart-bar-1` to `-4` in chart.css. */
export const SHADES = 4;
export const DASH = [8, 5];

/** The palette's colors by name, in order: `--chart-1` is Green. */
export const COLOR_NAMES = ['Green', 'Blue', 'Orange', 'Purple', 'Gold', 'Pink', 'Brown', 'Teal'];

/** The palette color a line is drawn in: its own, else its position's. */
function colorOf(colors: readonly (number | null)[], i: number): number {
  return colors[i] ?? (i % PALETTE) + 1;
}

/**
 * Line `i`'s color, as a CSS custom property name, and its dash, null for a solid line, given
 * every drawn line's chosen color in order. A line whose color an earlier line has is dashed.
 */
export function lineStyle(
  colors: readonly (number | null)[],
  i: number,
): { color: string; dash: number[] | null } {
  const n = colorOf(colors, i);
  const repeat = colors.slice(0, i).some((_, j) => colorOf(colors, j) === n);
  return { color: `--chart-${n}`, dash: repeat ? DASH : null };
}

/** Shade entry `i`'s fill and the solid strip drawn along the plot's bottom, as CSS names. */
export function shadeStyle(i: number): { fill: string; bar: string } {
  const n = (i % SHADES) + 1;
  return { fill: `--chart-shade-${n}`, bar: `--chart-bar-${n}` };
}

export function shadeText(name: string): string {
  return `Shaded: ${name} running`;
}

/**
 * uPlot data for `lines`: the union of their times in epoch seconds, then each line's values in
 * the viewer's temperature unit. A time a line has no point at is `undefined`, which uPlot draws
 * through; a point with no value is `null`, a gap.
 */
export function align(
  lines: ChartSeries[],
  temp: TempUnit,
): [number[], ...(number | null | undefined)[][]] {
  const at = (ts: string) => Date.parse(ts) / 1000;
  const xs = [...new Set(lines.flatMap((l) => l.items.map((p) => at(p.ts))))].sort((a, b) => a - b);
  const index = new Map(xs.map((x, i) => [x, i]));
  const ys = lines.map((l) => {
    const out: (number | null | undefined)[] = new Array(xs.length).fill(undefined);
    for (const p of l.items)
      out[index.get(at(p.ts))!] = p.value === null ? null : convert(p.value, l.unit, temp).value;
    return out;
  });
  return [xs, ...ys];
}

/**
 * A line's value as drawn at time `x`, given `align`'s times and the line's values: its value at
 * a point there, else interpolated between its points either side. Null before its first point,
 * after its last, and across a null (a gap), where nothing of the line is drawn.
 */
export function lineValueAt(
  xs: readonly number[],
  ys: readonly (number | null | undefined)[],
  x: number,
): number | null {
  let lo = -1;
  let hi = -1;
  for (let i = 0; i < xs.length; i++) {
    if (ys[i] === undefined) continue;
    if (xs[i]! <= x) lo = i;
    if (xs[i]! >= x) {
      hi = i;
      break;
    }
  }
  if (lo < 0 || hi < 0) return null;
  const a = ys[lo];
  const b = ys[hi];
  if (a == null || b == null) return null;
  if (lo === hi) return a;
  return a + ((b - a) * (x - xs[lo]!)) / (xs[hi]! - xs[lo]!);
}

/** The settings to write back: every entry as the panel holds it, unavailable ones included. */
export function writeSettings(st: ChartSettings): {
  lines: { device: string; property: string; label?: string; color?: number }[];
  shade: string[];
} {
  return {
    lines: st.lines.map((l) => ({
      device: l.device,
      property: l.property,
      ...(l.label === null ? {} : { label: l.label }),
      ...(l.color === null ? {} : { color: l.color }),
    })),
    shade: st.shade.map((s) => s.device),
  };
}

/** The devices whose readings change what the chart draws: its available entries'. */
export function chartDevices(st: ChartSettings): Set<string> {
  return new Set([
    ...st.lines.filter((l) => l.available).map((l) => l.device),
    ...st.shade.filter((s) => s.available).map((s) => s.device),
  ]);
}
