// SPDX-License-Identifier: Apache-2.0
import uPlot from 'uplot';
import type { Clock, Series } from './types';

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

/**
 * The value a live state event adds to a raw-resolution series for `property`, or null when it
 * adds nothing. An event no later than the series' last point is already in it: a chart re-checks
 * the latest event each time it loads. An event from before the window's start is outside the
 * chart.
 */
export function liveValue(
  series: Series,
  ev: { ts: string; state: Record<string, unknown> },
  property: string,
): number | null {
  if (series.resolution !== 'raw') return null;
  const at = Date.parse(ev.ts);
  if (at < Date.parse(series.from)) return null;
  const last = series.items.at(-1);
  if (last && at <= Date.parse(last.ts)) return null;
  const v = ev.state[property];
  return typeof v === 'number' ? v : v === 'ON' ? 1 : v === 'OFF' ? 0 : null;
}

/**
 * y-axis labels for uPlot's ticks `splits`, which are multiples of the tick step `incr`. Each
 * gets the step's decimals, so neighboring ticks never round to the same text.
 */
export function axisLabels(splits: number[], incr: number): string[] {
  let digits = 0;
  while (digits < 10 && Math.abs(incr * 10 ** digits - Math.round(incr * 10 ** digits)) > 1e-6)
    digits++;
  const opts = { minimumFractionDigits: digits, maximumFractionDigits: digits };
  return splits.map((v) => v.toLocaleString(undefined, opts));
}

let measure: CanvasRenderingContext2D | null = null;

/**
 * Pixels a y axis needs to show `labels` in uPlot's axis font: the widest label, uPlot's tick
 * (10 px) and gap (5 px), and 3 px to spare; at least `min`.
 */
export function axisSize(labels: string[] | null, min: number): number {
  if (!measure) {
    measure = document.createElement('canvas').getContext('2d')!;
    measure.font = '12px system-ui, sans-serif';
  }
  const ctx = measure;
  const widest = Math.max(0, ...(labels ?? []).map((l) => ctx.measureText(l).width));
  return Math.max(min, Math.ceil(widest) + 18);
}

/** Whether `clock`, or the locale's own clock when it is null, is 24-hour. */
export function uses24h(clock: Clock | null, locale?: string): boolean {
  if (clock) return clock === '24h';
  const { hourCycle } = new Intl.DateTimeFormat(locale, { hour: 'numeric' }).resolvedOptions();
  return hourCycle === 'h23' || hourCycle === 'h24';
}

/**
 * uPlot's `fmtDate` for `clock`. uPlot's own time templates are 12-hour (`{h}:{mm}{aa}`, and
 * `{h}{aa}` for hourly ticks), for the axis and the legend alike; on a 24-hour clock each
 * becomes `{HH}:{mm}`.
 */
export function chartDates(
  clock: Clock | null,
  locale?: string,
): (tpl: string) => (d: Date) => string {
  const h24 = uses24h(clock, locale);
  const to24 = (tpl: string) =>
    tpl.replaceAll('{h}{aa}', '{HH}:{mm}').replaceAll('{h}', '{HH}').replaceAll('{aa}', '');
  return (tpl) => uPlot.fmtDate(h24 ? to24(tpl) : tpl);
}
