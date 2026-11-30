<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { onDestroy, untrack } from 'svelte';
  import Chart from './Chart.svelte';
  import DailyChart from './DailyChart.svelte';
  import { get } from '../lib/api';
  import {
    convert,
    dateTime,
    displayUnit,
    duration,
    formatNumber,
    formatValue,
    label,
  } from '../lib/format';
  import type { ShownPanel } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';
  import type { Cycles, DailyCycles } from '../lib/types';

  let { panel, hours }: { panel: ShownPanel; hours: number } = $props();

  const RELOAD_MS = 30_000;

  let summary = $state<Cycles | null>(null);
  let daily = $state<DailyCycles | null>(null);
  let summaryError = $state<string | null>(null);
  let dailyError = $state<string | null>(null);
  let loadedAt = 0;
  let pending: ReturnType<typeof setTimeout> | null = null;

  const overlay = $derived(hours <= 24 * 30);
  const days = $derived(hours <= 24 * 7 ? 7 : hours <= 24 * 30 ? 30 : 365);
  const st = $derived(panel.settings);
  const base = $derived(`/panels/${encodeURIComponent(panel.id)}/cycles`);
  const ids = $derived(`cycles-${panel.id}`);
  // Loads and live reloads depend on values, not on the device and panel objects, which a
  // reloaded device or panel list replaces with equal copies. An edit changes `edited`.
  const edited = $derived(JSON.stringify(st));
  const deviceId = $derived(st.device);
  const prop = $derived(st.property);
  const device = $derived(app.devices[st.device]);
  const deviceLabel = $derived(device?.label ?? st.device);
  const own = $derived(device?.properties.find((p) => p.property === st.property));
  const cmpDevice = $derived(st.compare ? app.devices[st.compare.device] : undefined);
  const cmpProp = $derived(cmpDevice?.properties.find((p) => p.property === st.compare?.property));
  const cmpLabel = $derived(
    cmpDevice && st.compare
      ? `${cmpDevice.label} ${label(cmpProp, st.compare.property).toLowerCase()}`
      : null,
  );
  const cmpUnit = $derived(displayUnit(daily?.compare?.unit, app.tempUnit));
  const share = $derived(
    summary ? `${formatNumber((100 * summary.on_seconds) / (hours * 3600), '%')}%` : '—',
  );
  const rows = $derived([...(daily?.items ?? [])].reverse());

  function temp(v: number | null): string {
    if (v === null) return '—';
    return formatNumber(convert(v, daily?.compare?.unit, app.tempUnit).value, cmpUnit);
  }

  function dayName(date: string): string {
    return new Date(`${date}T12:00:00Z`).toLocaleDateString(undefined, {
      weekday: 'short',
      month: 'short',
      day: 'numeric',
      timeZone: 'UTC',
    });
  }

  // Each load bumps its counter; a response that is no longer the latest is dropped.
  let summarySeq = 0;
  let dailySeq = 0;

  async function loadSummary(): Promise<void> {
    const n = ++summarySeq;
    loadedAt = Date.now();
    const to = new Date();
    const from = new Date(to.getTime() - hours * 3600_000);
    const q = `from=${from.toISOString()}&to=${to.toISOString()}${overlay ? '&intervals=true' : ''}`;
    try {
      const r = await get<Cycles>(`${base}?${q}`);
      if (n !== summarySeq) return;
      summary = r;
      summaryError = null;
    } catch (e) {
      if (n === summarySeq) summaryError = (e as Error).message;
    }
  }

  async function loadDaily(): Promise<void> {
    const n = ++dailySeq;
    try {
      const r = await get<DailyCycles>(`${base}/daily?days=${days}`);
      if (n !== dailySeq) return;
      daily = r;
      dailyError = null;
    } catch (e) {
      if (n === dailySeq) dailyError = (e as Error).message;
    }
  }

  $effect(() => {
    void base;
    void edited;
    void hours;
    void app.resyncs;
    void loadSummary();
  });

  $effect(() => {
    void base;
    void edited;
    void days;
    void app.resyncs;
    void loadDaily();
  });

  // A running cycle keeps changing: reload the summary on live readings of the property, at most
  // every 30 s. The event already current when the page opened is not a new reading.
  const seen = untrack(() => app.lastEvent);
  $effect(() => {
    void app.tick;
    const ev = app.lastEvent;
    if (!ev || ev === seen || ev.device !== deviceId || !(prop in ev.state) || pending) return;
    const wait = Math.max(0, loadedAt + RELOAD_MS - Date.now());
    pending = setTimeout(() => {
      pending = null;
      void loadSummary();
    }, wait);
  });

  onDestroy(() => {
    if (pending) clearTimeout(pending);
  });
</script>

<section aria-labelledby="{ids}-heading">
  <h2 id="{ids}-heading">{panel.title}</h2>
  {#if summaryError}
    <p class="muted" role="status">Could not load cycles: {summaryError}</p>
  {/if}
  {#if summary}
    <div class="card">
      <dl class="kv">
        <dt>Times on</dt>
        <dd>{summary.starts}</dd>
        <dt>Average time on</dt>
        <dd>
          {duration(summary.avg_on_seconds)}
          {#if summary.completed < summary.starts}
            <span class="muted small">({summary.starts - summary.completed} still on)</span>
          {/if}
        </dd>
        <dt>Total time on</dt>
        <dd>{duration(summary.on_seconds)}</dd>
        <dt>Share of the period</dt>
        <dd>{share}</dd>
      </dl>
      <p class="muted small">
        On means {deviceLabel}
        {label(own, st.property).toLowerCase()} above {formatValue(own, st.above, app.tempUnit)}.
      </p>
    </div>
  {/if}

  {#if overlay && summary?.intervals}
    <div class="overlay">
      {#if cmpDevice && st.compare}
        <Chart
          deviceId={cmpDevice.id}
          property={st.compare.property}
          title={`${cmpLabel} and time on`}
          {hours}
          shade={summary.intervals}
          uid="{ids}-overlay"
        />
      {:else}
        <Chart
          deviceId={st.device}
          property={st.property}
          title={`${deviceLabel} ${label(own, st.property).toLowerCase()} and time on`}
          {hours}
          shade={summary.intervals}
          uid="{ids}-overlay"
        />
      {/if}
      <p class="muted small key">
        <span class="swatch" aria-hidden="true"></span> Shaded: {deviceLabel} on ({panel.title})
      </p>
      {#if summary.intervals.length}
        <details class="periods">
          <summary>Times on in this period ({summary.intervals.length})</summary>
          <ul>
            {#each [...summary.intervals].reverse() as iv (iv.start)}
              {@const secs = (Date.parse(iv.end) - Date.parse(iv.start)) / 1000}
              <li>
                {#if iv.ongoing}
                  {dateTime(iv.start, app.site?.timezone)}, still on ({duration(secs)} so far)
                {:else}
                  {dateTime(iv.start, app.site?.timezone)} to {dateTime(iv.end, app.site?.timezone)}
                  ({duration(secs)})
                {/if}
              </li>
            {/each}
          </ul>
        </details>
      {/if}
    </div>
  {/if}

  {#if dailyError}
    <p class="muted" role="status">Could not load cycles by day: {dailyError}</p>
  {/if}
  {#if daily}
    <h3>By day</h3>
    <div class="card">
      <DailyChart {daily} compareLabel={cmpLabel} />
    </div>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="table-wrap card" tabindex="0" role="region" aria-labelledby="{ids}-days">
      <table>
        <caption id="{ids}-days">Cycles by day, newest first ({daily.timezone})</caption>
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Times on</th>
            <th scope="col">Average time on</th>
            <th scope="col">Total time on</th>
            {#if daily.compare}
              <th scope="col">{cmpLabel ?? 'Compare'} low ({cmpUnit})</th>
              <th scope="col"><span class="sr-only">{cmpLabel ?? 'Compare'}</span> Average</th>
              <th scope="col"><span class="sr-only">{cmpLabel ?? 'Compare'}</span> High</th>
            {/if}
          </tr>
        </thead>
        <tbody>
          {#each rows as d, i (d.date)}
            <tr>
              <th scope="row">
                {dayName(d.date)}
                {#if i === 0}<span class="muted small">so far</span>{/if}
              </th>
              <td>{d.starts}</td>
              <td>{duration(d.avg_on_seconds)}</td>
              <td>{duration(d.on_seconds)}</td>
              {#if daily.compare}
                <td>{temp(d.compare_min)}</td>
                <td>{temp(d.compare_avg)}</td>
                <td>{temp(d.compare_max)}</td>
              {/if}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  {/if}
</section>

<style>
  .overlay {
    margin-top: var(--gap);
  }
  .key {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .swatch {
    display: inline-block;
    width: 14px;
    height: 14px;
    border-radius: 3px;
    border: 1px solid var(--border);
    border-bottom: 3px solid var(--chart-bar);
    background: var(--chart-shade);
  }
  .periods ul {
    margin: 6px 0 0;
    padding-left: 1.25rem;
  }
  .table-wrap {
    margin-top: var(--gap);
    max-height: 420px;
    overflow: auto;
    padding: 0;
  }
  .table-wrap:focus-visible {
    outline: 3px solid var(--focus);
    outline-offset: 2px;
  }
  table {
    border-collapse: collapse;
    width: 100%;
    font-variant-numeric: tabular-nums;
  }
  caption {
    text-align: left;
    padding: 10px 12px;
    color: var(--muted);
    font-size: 0.875rem;
  }
  th,
  td {
    padding: 6px 12px;
    text-align: right;
    border-top: 1px solid var(--border);
    white-space: nowrap;
  }
  th[scope='row'],
  thead th:first-child {
    text-align: left;
  }
  thead th {
    position: sticky;
    top: 0;
    background: var(--surface);
    font-weight: 600;
  }
</style>
