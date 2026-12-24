<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import uPlot from 'uplot';
  import 'uplot/dist/uPlot.min.css';
  import { onDestroy, untrack } from 'svelte';
  import { get } from '../../../lib/api';
  import { axisLabels, axisSize, chartDates, windowRange } from '../../../lib/chart';
  import { convert, dateTime, displayUnit, formatNumber } from '../../../lib/format';
  import type { ShownPanel } from '../../../lib/locationPanels';
  import { app } from '../../../lib/state.svelte';
  import { align, chartDevices, lineStyle, lineValueAt, shadeStyle, shadeText } from './chartPanel';
  import type { ChartData, ChartSeries, ChartSettings } from './types';

  let { panel, hours, level = 2 }: { panel: ShownPanel; hours: number; level?: 2 | 3 } = $props();

  const RELOAD_MS = 30_000;
  const HEIGHT = 260;
  /** How near, vertically in CSS pixels, a line's value at the reticle's time must be to the
   * reticle to be bold; also how far past a line's end point that value reaches. */
  const FOCUS_PX = 16;
  /** uPlot's horizontal pick distance: large enough that it picks each line's nearest point in time. */
  const PICK_PX = 1e9;

  const id = $derived(panel.id);
  const ids = $derived(`chart-${panel.id}`);
  const devices = $derived(chartDevices(panel.settings as ChartSettings));

  let data = $state<ChartData | null>(null);
  /** Each drawn line's chosen color, in order, which its style depends on. */
  const colors = $derived(data?.lines.map((l) => l.color) ?? []);
  let error = $state<string | null>(null);
  let span: [number, number] = [0, 0];
  let loadedAt = 0;
  let pending: ReturnType<typeof setTimeout> | null = null;
  // Each load bumps it; a response that is no longer the latest is dropped.
  let seq = 0;

  let el: HTMLDivElement | undefined = $state();
  let card: HTMLElement | undefined = $state();
  let plot: uPlot | null = null;
  /** What the current plot draws, which the readout reads: its lines, their display units and
   * their aligned data. */
  let drawn = $state.raw<{
    lines: ChartSeries[];
    units: string[];
    aligned: ReturnType<typeof align>;
  } | null>(null);
  /** uPlot's cursor point per series while the reticle is on a point, else null. */
  let idxs = $state<(number | null)[] | null>(null);
  /** The uPlot series index of the line under the reticle. */
  let focused = $state<number | null>(null);
  /** A redraw asked for while the readout was shown, drawn once it hides. */
  let held = $state(false);
  let ro: ResizeObserver | null = null;

  const temp = $derived(app.tempUnit);
  const empty = $derived(
    !!data &&
      data.lines.every((l) => l.items.length === 0) &&
      data.shade.every((s) => s.intervals.length === 0),
  );

  async function load(): Promise<void> {
    const n = ++seq;
    loadedAt = Date.now();
    const to = new Date();
    const from = new Date(to.getTime() - hours * 3600_000);
    const window: [number, number] = [from.getTime() / 1000, to.getTime() / 1000];
    const q = `from=${from.toISOString()}&to=${to.toISOString()}`;
    try {
      const r = await get<ChartData>(`/panels/${encodeURIComponent(id)}/chart?${q}`);
      if (n !== seq) return;
      span = window;
      data = r;
      error = null;
    } catch (e) {
      if (n === seq) error = (e as Error).message;
    }
  }

  function css(name: string): string {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  // Each appliance gets a pale fill behind the lines and its own solid strip along the bottom,
  // so overlapping periods stay apart.
  function drawShade(u: uPlot): void {
    if (!data) return;
    const { left, top, width, height } = u.bbox;
    const strip = 4 * devicePixelRatio;
    u.ctx.save();
    data.shade.forEach((s, i) => {
      const style = shadeStyle(i);
      const fill = css(style.fill);
      const bar = css(style.bar);
      const y = top + height - strip * (i + 1);
      for (const iv of s.intervals) {
        const a = Math.max(u.valToPos(Date.parse(iv.start) / 1000, 'x', true), left);
        const b = Math.min(u.valToPos(Date.parse(iv.end) / 1000, 'x', true), left + width);
        if (b <= a) continue;
        u.ctx.fillStyle = fill;
        u.ctx.fillRect(a, top, b - a, height);
        u.ctx.fillStyle = bar;
        u.ctx.fillRect(a, y, Math.max(b - a, 1), strip);
      }
    });
    u.ctx.restore();
  }

  function draw(): void {
    if (!el || !data) return;
    if (idxs) {
      held = true;
      return;
    }
    plot?.destroy();
    const d = data;
    const aligned = align(d.lines, temp);
    drawn = { lines: d.lines, units: d.lines.map((l) => displayUnit(l.unit, temp)), aligned };
    focused = null;
    const grid = css('--chart-grid');
    const axis = { stroke: css('--muted'), grid: { stroke: grid }, ticks: { stroke: grid } };
    const tz = app.site?.timezone;
    const sides = (['left', 'right'] as const).filter((s) => d.lines.some((l) => l.axis === s));
    const opts: uPlot.Options = {
      width: el.clientWidth,
      height: HEIGHT,
      legend: { show: false },
      ...(tz ? { tzDate: (ts: number) => uPlot.tzDate(new Date(ts * 1000), tz) } : {}),
      fmtDate: chartDates(app.clock),
      cursor: {
        drag: { x: false, y: false },
        // The card's pointerleave hides the reticle, so it stays while the pointer moves to the
        // readout below the plot.
        bind: { mouseleave: () => null },
        hover: { prox: PICK_PX },
        focus: {
          prox: FOCUS_PX,
          dist: (u, i, _idx, _valPos, curPos) => {
            const left = u.cursor.left!;
            const x = u.posToVal(left, 'x');
            const slack = u.posToVal(left + FOCUS_PX, 'x') - x;
            const y = lineValueAt(aligned[0], aligned[i]!, x, slack);
            return y === null ? Infinity : u.valToPos(y, u.series[i]!.scale!) - curPos;
          },
        },
      },
      focus: { alpha: 1 },
      scales: { x: { time: true, range: windowRange(span) } },
      hooks: {
        drawClear: [drawShade],
        setCursor: [
          (u) => {
            idxs = u.cursor.idx == null ? null : [...u.cursor.idxs!];
            if (!idxs) focused = null;
          },
        ],
        setSeries: [
          (_u, i, o) => {
            if ((o as { focus?: boolean }).focus) focused = i;
          },
        ],
      },
      axes: [
        axis,
        ...sides.map((side) => ({
          ...axis,
          scale: side,
          side: side === 'left' ? 3 : 1,
          label: displayUnit(d.lines.find((l) => l.axis === side)?.unit, temp),
          ...(side === 'right' ? { grid: { show: false } } : {}),
          size: (_u: uPlot, labels: string[] | null) => axisSize(labels, 56),
          values: (_u: uPlot, vals: number[], _i: number, _s: number, incr: number) =>
            axisLabels(vals, incr),
        })),
      ],
      series: [
        {},
        ...d.lines.map((l, i) => {
          const style = lineStyle(
            d.lines.map((x) => x.color),
            i,
          );
          const unit = displayUnit(l.unit, temp);
          return {
            label: l.label,
            scale: l.axis,
            stroke: css(style.color),
            width: 2,
            ...(style.dash ? { dash: style.dash } : {}),
            spanGaps: false,
            value: (_u: uPlot, v: number | null) =>
              v === null ? '—' : `${formatNumber(v, unit)} ${unit}`,
          };
        }),
      ],
    };
    plot = new uPlot(opts, aligned as uPlot.AlignedData, el);
  }

  function hide(): void {
    if (!plot || plot.cursor.left! < 0) return;
    plot.setCursor({ left: -10, top: -10 });
    idxs = null;
    focused = null;
  }

  $effect(() => {
    if (held && !idxs) {
      held = false;
      untrack(draw);
    }
  });

  $effect(() => {
    const outside = (e: MouseEvent) => {
      if (card && !card.contains(e.target as Node)) hide();
    };
    const hidden = () => {
      if (document.hidden) hide();
    };
    document.addEventListener('click', outside, true);
    window.addEventListener('blur', hide);
    document.addEventListener('visibilitychange', hidden);
    return () => {
      document.removeEventListener('click', outside, true);
      window.removeEventListener('blur', hide);
      document.removeEventListener('visibilitychange', hidden);
    };
  });

  const readout = $derived.by(() => {
    if (!drawn || !idxs) return null;
    const [xs, ...ys] = drawn.aligned;
    const tz = app.site?.timezone;
    return drawn.lines.map((l, i) => {
      const at = idxs![i + 1];
      if (at == null) return { time: '—', value: '—' };
      const v = ys[i]![at];
      const unit = drawn!.units[i]!;
      const time = dateTime(new Date(xs[at]! * 1000).toISOString(), tz, app.clock);
      return {
        time: l.resolution === 'hour' ? `${time} (hourly average)` : time,
        value: v == null ? '—' : `${formatNumber(v, unit)} ${unit}`.trim(),
      };
    });
  });

  // Reload over a new range, when the panel list is reloaded (which a `site` event does, and an
  // edit of this panel), and on reconnect.
  $effect(() => {
    void id;
    void hours;
    void app.panels;
    void app.resyncs;
    void load();
  });

  $effect(() => {
    void temp;
    void app.site?.timezone;
    void app.scheme;
    void app.clock;
    if (data && el) untrack(draw);
  });

  // Readings from the chart's devices move it on, at most every 30 s. The event already current
  // when the page opened is not a new reading.
  let handled = untrack(() => app.lastEvent);
  $effect(() => {
    void app.tick;
    const ev = app.lastEvent;
    if (!ev || ev === handled) return;
    handled = ev;
    if (pending || !untrack(() => devices).has(ev.device)) return;
    const wait = Math.max(0, loadedAt + RELOAD_MS - Date.now());
    pending = setTimeout(() => {
      pending = null;
      void load();
    }, wait);
  });

  $effect(() => {
    if (!el) return;
    ro = new ResizeObserver(() => plot?.setSize({ width: el!.clientWidth, height: HEIGHT }));
    ro.observe(el);
    return () => ro?.disconnect();
  });

  onDestroy(() => {
    if (pending) clearTimeout(pending);
    plot?.destroy();
  });

  // The text alternative (`latest`, `periods`) says what the chart draws and nothing it does not
  // (no statistics).
  function latest(line: ChartData['lines'][number]): string {
    const last = line.items.findLast((p) => p.value !== null);
    if (!last) return 'no readings';
    const u = displayUnit(line.unit, temp);
    const v = `${formatNumber(convert(last.value!, line.unit, temp).value, u)} ${u}`.trim();
    return `latest ${v} at ${dateTime(last.ts, app.site?.timezone, app.clock)}`;
  }

  function periods(s: ChartData['shade'][number]): string {
    if (!s.intervals.length) return 'not running in this period';
    const tz = app.site?.timezone;
    return s.intervals
      .map((iv) =>
        iv.ongoing
          ? `running since ${dateTime(iv.start, tz, app.clock)}, and now`
          : `running from ${dateTime(iv.start, tz, app.clock)} to ${dateTime(iv.end, tz, app.clock)}`,
      )
      .join('; ');
  }
</script>

{#snippet key(cols: (number | null)[], i: number)}
  {@const style = lineStyle(cols, i)}
  <svg class="key" width="28" height="12" aria-hidden="true">
    <line
      x1="2"
      y1="6"
      x2="26"
      y2="6"
      stroke="var({style.color})"
      stroke-width="3"
      stroke-dasharray={style.dash?.join(' ')}
    />
  </svg>
{/snippet}

<section aria-labelledby="{ids}-heading">
  <svelte:element this={`h${level}`} id="{ids}-heading">{panel.title}</svelte:element>
  {#if error}
    <p class="muted" role="status">Could not load the chart: {error}</p>
  {/if}
  <figure
    bind:this={card}
    class="card chart"
    aria-labelledby="{ids}-heading"
    onpointerdown={() => plot?.syncRect(true)}
    onpointerleave={(e) => {
      if (e.pointerType === 'mouse') hide();
    }}
  >
    {#if data}
      <figcaption>
        <ul class="legend">
          {#each data.lines as l, i (`${l.device_id} ${l.property}`)}
            {@const unit = displayUnit(l.unit, temp)}
            <li>
              {@render key(colors, i)}
              {l.label}{unit ? ` (${unit})` : ''}
            </li>
          {/each}
          {#each data.shade as s, i (s.device_id)}
            {@const style = shadeStyle(i)}
            <li>
              <span
                class="swatch"
                aria-hidden="true"
                style="background: var({style.fill}); border-bottom-color: var({style.bar})"
              ></span>
              {shadeText(s.name)}
            </li>
          {/each}
        </ul>
      </figcaption>
      {#if empty}
        <p class="muted">No data in this period yet.</p>
      {/if}
    {/if}
    <div bind:this={el} class="plot" aria-hidden="true"></div>
    {#if readout && drawn}
      {@const drawnColors = drawn.lines.map((l) => l.color)}
      <table class="readout">
        <thead>
          <tr><th scope="col">Line</th><th scope="col">Time</th><th scope="col">Value</th></tr>
        </thead>
        <tbody>
          {#each drawn.lines as l, i (`${l.device_id} ${l.property}`)}
            <tr class:focused={focused === i + 1} aria-current={focused === i + 1 || undefined}>
              <th scope="row">{@render key(drawnColors, i)} {l.label}</th>
              <td>{readout[i]!.time}</td>
              <td class="value">{readout[i]!.value}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    {/if}
    {#if data && !empty}
      <div class="sr-only">
        <p>Over the last {hours} hours:</p>
        <ul>
          {#each data.lines as l (`${l.device_id} ${l.property}`)}
            <li>{l.label}: {latest(l)}</li>
          {/each}
          {#each data.shade as s (s.device_id)}
            <li>{s.name}: {periods(s)}</li>
          {/each}
        </ul>
      </div>
    {/if}
  </figure>
</section>

<style>
  .chart {
    margin: 0;
  }
  .plot {
    width: 100%;
    min-height: 10px;
  }
  .legend {
    list-style: none;
    margin: 0 0 8px;
    padding: 0;
    display: flex;
    flex-wrap: wrap;
    gap: 4px 16px;
    font-size: 0.875rem;
  }
  .legend li {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .readout {
    width: 100%;
    margin-top: 4px;
    border-collapse: collapse;
    font-size: 0.875rem;
  }
  .readout th,
  .readout td {
    padding: 2px 8px 2px 0;
    text-align: left;
    font-weight: normal;
  }
  .readout thead th {
    color: var(--muted);
  }
  .readout .value,
  .readout thead th:last-child {
    text-align: right;
    font-variant-numeric: tabular-nums;
  }
  .readout tr.focused th,
  .readout tr.focused td {
    font-weight: 700;
  }
  .readout .key {
    vertical-align: middle;
  }
  .swatch {
    display: inline-block;
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid var(--border);
    border-bottom-width: 3px;
    border-bottom-style: solid;
  }
</style>
