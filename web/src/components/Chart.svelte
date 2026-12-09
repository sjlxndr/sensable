<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import uPlot from 'uplot';
  import 'uplot/dist/uPlot.min.css';
  import { onDestroy, untrack, type Snippet } from 'svelte';
  import { get } from '../lib/api';
  import { axisLabels, axisSize, chartDates, liveValue } from '../lib/chart';
  import { convert, displayUnit, formatNumber, type TempUnit } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { Series } from '../lib/types';
  import PropertyName from './PropertyName.svelte';

  let {
    deviceId,
    property,
    title,
    calculated = false,
    hours,
    step = false,
    uid,
    actions,
  }: {
    deviceId: string;
    property: string;
    title: string;
    /** Whether Sensable calculates the property, which marks the heading. */
    calculated?: boolean;
    hours: number;
    step?: boolean;
    /** Distinguishes two charts of the same property on one page. */
    uid?: string;
    /** Controls shown in the chart's caption. */
    actions?: Snippet;
  } = $props();

  // The readings route's maximum (`le=20000` on `readings` in app/src/sensable/api/routes.py). Its
  // default of 5,000 falls short of a year's 8,760 hourly points.
  const LIMIT = 20000;

  const hid = $derived(`chart-${uid ?? property}`);
  // The load and live-append effects read these rather than the props, so an equal copy of the
  // device from a reloaded device list neither refetches nor appends the last reading again.
  const source = $derived(
    `/devices/${encodeURIComponent(deviceId)}/properties/${encodeURIComponent(property)}/readings`,
  );
  const dev = $derived(deviceId);
  const prop = $derived(property);
  // Only the latest request's response is drawn; `shown` is the source the series came from.
  let requests = 0;
  let shown: string | null = null;

  let el: HTMLDivElement | undefined = $state();
  let plot: uPlot | null = null;
  let series = $state<Series | null>(null);
  let error = $state<string | null>(null);
  let ro: ResizeObserver | null = null;

  const unit = $derived(displayUnit(series?.unit, app.tempUnit));

  function css(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function build(s: Series, temp: TempUnit): uPlot.AlignedData {
    const xs: number[] = [];
    const ys: (number | null)[] = [];
    const lo: (number | null)[] = [];
    const hi: (number | null)[] = [];
    const c = (v: number | null | undefined) =>
      v === null || v === undefined ? null : convert(v, s.unit, temp).value;
    for (const p of s.items) {
      xs.push(new Date(p.ts).getTime() / 1000);
      ys.push(c(p.value));
      lo.push(c(p.min ?? p.value));
      hi.push(c(p.max ?? p.value));
    }
    return s.resolution === 'hour' ? [xs, ys, lo, hi] : [xs, ys];
  }

  function draw(): void {
    if (!el || !series) return;
    plot?.destroy();
    const data = build(series, app.tempUnit);
    const line = css('--chart-line');
    const grid = css('--chart-grid');
    const axis = { stroke: css('--muted'), grid: { stroke: grid }, ticks: { stroke: grid } };
    const fmt = (_u: uPlot, v: number | null) =>
      v === null ? '—' : `${formatNumber(v, unit)} ${unit}`;
    const tz = app.site?.timezone;
    const opts: uPlot.Options = {
      width: el.clientWidth,
      height: 220,
      legend: { show: true, live: true },
      ...(tz ? { tzDate: (ts: number) => uPlot.tzDate(new Date(ts * 1000), tz) } : {}),
      fmtDate: chartDates(app.clock),
      cursor: { drag: { x: false, y: false } },
      scales: { x: { time: true } },
      axes: [
        axis,
        {
          ...axis,
          size: (_u, labels) => axisSize(labels, 56),
          values: (_u, vals, _i, _s, incr) => axisLabels(vals, incr),
        },
      ],
      series: [
        {},
        {
          label: title,
          stroke: line,
          width: 2,
          value: fmt,
          paths: step ? uPlot.paths.stepped!({ align: 1 }) : undefined,
          spanGaps: false,
        },
        ...(series.resolution === 'hour'
          ? [
              { label: 'Min', stroke: 'transparent', value: fmt, show: true },
              { label: 'Max', stroke: 'transparent', value: fmt, show: true },
            ]
          : []),
      ],
      bands: series.resolution === 'hour' ? [{ series: [3, 2], fill: css('--chart-band') }] : [],
    };
    plot = new uPlot(opts, data, el);
  }

  async function load(): Promise<void> {
    const to = new Date();
    const from = new Date(to.getTime() - hours * 3600_000);
    const src = source;
    const req = ++requests;
    if (src !== shown) {
      plot?.destroy();
      plot = null;
      series = null;
      shown = null;
    }
    try {
      const s = await get<Series>(
        `${src}?from=${from.toISOString()}&to=${to.toISOString()}&limit=${LIMIT}`,
      );
      if (req !== requests) return;
      series = s;
      shown = src;
      error = null;
    } catch (e) {
      if (req !== requests) return;
      error = (e as Error).message;
    }
  }

  $effect(() => {
    void hours;
    void app.resyncs;
    void load();
  });

  $effect(() => {
    void app.tempUnit;
    void app.site?.timezone;
    void app.scheme;
    void app.clock;
    void title;
    if (series && el) untrack(draw);
  });

  // Live updates: append to raw-resolution series.
  $effect(() => {
    void app.tick;
    const ev = app.lastEvent;
    const p = prop;
    if (!ev || ev.device !== dev || !series) return;
    // Untracked: the check and the push read the array the push writes, which would re-run this
    // effect.
    untrack(() => {
      const num = liveValue(series!, ev, p);
      if (num === null) return;
      series!.items.push({ ts: ev.ts, value: num });
      plot?.setData(build(series!, app.tempUnit));
    });
  });

  $effect(() => {
    if (!el) return;
    ro = new ResizeObserver(() => plot?.setSize({ width: el!.clientWidth, height: 220 }));
    ro.observe(el);
    return () => ro?.disconnect();
  });

  onDestroy(() => plot?.destroy());

  const summary = $derived.by(() => {
    const vals = (series?.items ?? []).map((p) => p.value).filter((v): v is number => v !== null);
    if (!vals.length) return null;
    const c = (v: number) => formatNumber(convert(v, series?.unit, app.tempUnit).value, unit);
    return {
      min: c(Math.min(...vals)),
      max: c(Math.max(...vals)),
      last: c(vals[vals.length - 1]!),
      n: vals.length,
    };
  });
</script>

<figure class="card chart" aria-labelledby={hid}>
  <figcaption class="row spread">
    <h3 id={hid}><PropertyName name={title} {calculated} /></h3>
    {#if summary}
      <span class="muted small">
        latest {summary.last} · min {summary.min} · max {summary.max}
        {unit}
      </span>
    {/if}
    {@render actions?.()}
  </figcaption>
  {#if error}
    <p class="muted">Could not load history: {error}</p>
  {:else if series && series.items.length === 0}
    <p class="muted">No data in this period yet.</p>
  {/if}
  <div bind:this={el} class="plot" aria-hidden="true"></div>
  {#if summary}
    <p class="sr-only">
      {title} over the last {hours} hours: {summary.n} readings, minimum {summary.min}, maximum
      {summary.max}, latest {summary.last}
      {unit}.
    </p>
  {/if}
</figure>

<style>
  .chart {
    margin: 0;
  }
  .plot {
    width: 100%;
    min-height: 10px;
  }
  .plot :global(.u-legend) {
    font-size: 0.8rem;
    color: var(--muted);
  }
</style>
