<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { onDestroy } from 'svelte';
  import Chart from './Chart.svelte';
  import DailyChart from './DailyChart.svelte';
  import { get } from '../lib/api';
  import { convert, displayUnit, duration, formatNumber, formatValue, label } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { CycleConfig, Cycles, DailyCycles, Device } from '../lib/types';

  let { device, cfg, hours }: { device: Device; cfg: CycleConfig; hours: number } = $props();

  const RELOAD_MS = 30_000;

  let summary = $state<Cycles | null>(null);
  let daily = $state<DailyCycles | null>(null);
  let error = $state<string | null>(null);
  let loadedAt = 0;
  let pending: ReturnType<typeof setTimeout> | null = null;

  const overlay = $derived(hours <= 24 * 30);
  const days = $derived(hours <= 24 * 7 ? 7 : hours <= 24 * 30 ? 30 : 365);
  const own = $derived(device.properties.find((p) => p.property === cfg.property));
  const cmpDevice = $derived(cfg.compare ? app.devices[cfg.compare.device_id] : undefined);
  const cmpProp = $derived(cmpDevice?.properties.find((p) => p.property === cfg.compare?.property));
  const cmpLabel = $derived(
    cmpDevice && cfg.compare
      ? `${cmpDevice.label} ${label(cmpProp, cfg.compare.property).toLowerCase()}`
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

  async function load(): Promise<void> {
    loadedAt = Date.now();
    const to = new Date();
    const from = new Date(to.getTime() - hours * 3600_000);
    const id = encodeURIComponent(device.id);
    const q = `from=${from.toISOString()}&to=${to.toISOString()}${overlay ? '&intervals=true' : ''}`;
    try {
      [summary, daily] = await Promise.all([
        get<Cycles>(`/devices/${id}/cycles?${q}`),
        get<DailyCycles>(`/devices/${id}/cycles/daily?days=${days}`),
      ]);
      error = null;
    } catch (e) {
      error = (e as Error).message;
    }
  }

  $effect(() => {
    void hours;
    void device.id;
    void load();
  });

  // A running cycle keeps changing: reload on live readings of the property, at most every 30 s.
  $effect(() => {
    void app.tick;
    const ev = app.lastEvent;
    if (!ev || ev.device !== device.id || !(cfg.property in ev.state) || pending) return;
    const wait = Math.max(0, loadedAt + RELOAD_MS - Date.now());
    pending = setTimeout(() => {
      pending = null;
      void load();
    }, wait);
  });

  onDestroy(() => {
    if (pending) clearTimeout(pending);
  });
</script>

<section aria-labelledby="cyc">
  <h2 id="cyc">Cycles</h2>
  {#if error}
    <p class="muted">Could not load cycles: {error}</p>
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
        On means {label(own, cfg.property).toLowerCase()} above {formatValue(
          own,
          cfg.above,
          app.tempUnit,
        )}.
      </p>
    </div>
  {/if}

  {#if overlay && summary?.intervals}
    <div class="overlay">
      {#if cmpDevice && cfg.compare}
        <Chart
          deviceId={cmpDevice.id}
          property={cfg.compare.property}
          title={`${cmpLabel} and time on`}
          {hours}
          shade={summary.intervals}
          uid="cycles-overlay"
        />
      {:else}
        <Chart
          deviceId={device.id}
          property={cfg.property}
          title={`${label(own, cfg.property)} and time on`}
          {hours}
          shade={summary.intervals}
          uid="cycles-overlay"
        />
      {/if}
      <p class="muted small key">
        <span class="swatch" aria-hidden="true"></span> Shaded: {device.label} on
      </p>
    </div>
  {/if}

  {#if daily}
    <h3>By day</h3>
    <div class="card">
      <DailyChart {daily} compareLabel={cmpLabel} />
    </div>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="table-wrap card" tabindex="0" role="region" aria-labelledby="cyc-days">
      <table>
        <caption id="cyc-days">Cycles by day, newest first ({daily.timezone})</caption>
        <thead>
          <tr>
            <th scope="col">Day</th>
            <th scope="col">Times on</th>
            <th scope="col">Average</th>
            <th scope="col">Total on</th>
            {#if daily.compare}
              <th scope="col">{cmpLabel ?? 'Compare'} low ({cmpUnit})</th>
              <th scope="col">Average</th>
              <th scope="col">High</th>
            {/if}
          </tr>
        </thead>
        <tbody>
          {#each rows as d (d.date)}
            <tr>
              <th scope="row">{dayName(d.date)}</th>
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
    background: var(--chart-shade);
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
