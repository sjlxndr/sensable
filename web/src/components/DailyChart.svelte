<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import uPlot from 'uplot';
  import 'uplot/dist/uPlot.min.css';
  import { onDestroy } from 'svelte';
  import { convert, displayUnit, formatNumber } from '../lib/format';
  import { axisLabels, axisSize } from '../lib/chart';
  import { app } from '../lib/state.svelte';
  import type { DailyCycles } from '../lib/types';

  let { daily, compareLabel }: { daily: DailyCycles; compareLabel: string | null } = $props();

  let el: HTMLDivElement | undefined = $state();
  let plot: uPlot | null = null;
  let ro: ResizeObserver | null = null;

  const tempUnit = $derived(displayUnit(daily.compare?.unit, app.tempUnit));

  function css(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function draw(): void {
    if (!el) return;
    plot?.destroy();
    const xs = daily.items.map((d) => Date.parse(`${d.date}T00:00:00Z`) / 1000);
    const hoursOn = daily.items.map((d) => d.on_seconds / 3600);
    const low = daily.items.map((d) =>
      d.compare_min === null
        ? null
        : convert(d.compare_min, daily.compare?.unit, app.tempUnit).value,
    );
    const grid = css('--chart-grid');
    const axis = { stroke: css('--muted'), grid: { stroke: grid }, ticks: { stroke: grid } };
    const day = (v: number) =>
      new Date(v * 1000).toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
        timeZone: 'UTC',
      });
    const opts: uPlot.Options = {
      width: el.clientWidth,
      height: 220,
      legend: { show: true, live: true },
      cursor: { drag: { x: false, y: false } },
      tzDate: (ts) => uPlot.tzDate(new Date(ts * 1000), 'UTC'),
      scales: {
        // Half a day either side, so the first and last bars are drawn whole.
        x: { time: true, range: (_u, lo, hi) => [lo - 43200, hi + 43200] },
        h: { range: (_u, _lo, hi) => [0, Math.max(1, hi)] },
        t: {},
      },
      axes: [
        {
          ...axis,
          incrs: [1, 2, 7, 14, 30, 61, 91].map((d) => d * 86400),
          values: (_u, vals) => vals.map(day),
        },
        { ...axis, scale: 'h', size: 48, values: (_u, vals) => vals.map((v) => `${v} h`) },
        ...(daily.compare
          ? [
              {
                ...axis,
                scale: 't',
                side: 1,
                size: (_u: uPlot, labels: string[] | null) => axisSize(labels, 56),
                grid: { show: false },
                values: (_u: uPlot, vals: number[], _i: number, _s: number, incr: number) =>
                  axisLabels(vals, incr).map((l) => `${l} ${tempUnit}`),
              },
            ]
          : []),
      ],
      series: [
        { value: (_u, v) => (v === null ? '—' : day(v)) },
        {
          label: 'Time on',
          scale: 'h',
          fill: css('--chart-bar'),
          stroke: css('--chart-bar'),
          paths: uPlot.paths.bars!({ size: [0.6, 40] }),
          points: { show: false },
          value: (_u, v) => (v === null ? '—' : `${formatNumber(v, 'h')} h`),
        },
        ...(daily.compare
          ? [
              {
                label: compareLabel ? `${compareLabel} low` : 'Low',
                scale: 't',
                stroke: css('--chart-line'),
                width: 2,
                value: (_u: uPlot, v: number | null) =>
                  v === null ? '—' : `${formatNumber(v, tempUnit)} ${tempUnit}`,
              },
            ]
          : []),
      ],
    };
    plot = new uPlot(opts, daily.compare ? [xs, hoursOn, low] : [xs, hoursOn], el);
  }

  $effect(() => {
    void daily;
    void app.tempUnit;
    if (el) draw();
  });

  $effect(() => {
    if (!el) return;
    ro = new ResizeObserver(() => plot?.setSize({ width: el!.clientWidth, height: 220 }));
    ro.observe(el);
    return () => ro?.disconnect();
  });

  onDestroy(() => plot?.destroy());
</script>

<div bind:this={el} class="plot" aria-hidden="true"></div>

<style>
  .plot {
    width: 100%;
    min-height: 10px;
  }
  .plot :global(.u-legend) {
    font-size: 0.8rem;
    color: var(--muted);
  }
</style>
