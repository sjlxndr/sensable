<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { undismissed } from '../lib/alerts';
  import { ago, cardProperties, formatValue, label, linkQuality } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { Device } from '../lib/types';
  import FirmwarePill from './FirmwarePill.svelte';
  import PropertyName from './PropertyName.svelte';

  let { device }: { device: Device } = $props();

  const shown = $derived(cardProperties(device));
  const lqi = $derived(linkQuality(device.state.linkquality));
  const battery = $derived(device.state.battery as number | undefined);
  const firing = $derived(
    undismissed(app.alerts, app.now).filter((a) => a.device_id === device.id),
  );
</script>

<a class="card device" href="/devices/{encodeURIComponent(device.id)}">
  <div class="row spread">
    <h3>{device.label}</h3>
    <span class="row">
      {#if device.availability === 'offline'}
        <span class="badge crit">Offline</span>
      {:else if firing.length}
        <span class="badge {firing.some((a) => a.severity === 'critical') ? 'crit' : 'warn'}">
          {firing.length} alert{firing.length > 1 ? 's' : ''}
        </span>
      {/if}
      <FirmwarePill firmware={device.firmware} />
    </span>
  </div>
  {#if shown.length}
    <dl class="values">
      {#each shown as p (p.property)}
        <div>
          <dt><PropertyName name={label(p, p.property)} calculated={p.derived} /></dt>
          <dd>{formatValue(p, device.state[p.property], app.tempUnit)}</dd>
        </div>
      {/each}
    </dl>
  {:else}
    <p class="muted small">No readings yet.</p>
  {/if}
  <p class="row meta muted small">
    <span>Seen {ago(device.last_seen, app.now)}</span>
    {#if battery !== undefined}
      <span class:warn={battery <= 20}>· Battery {battery}%</span>
    {/if}
    {#if lqi}
      <span class="lqi {lqi.level}">· Link {lqi.text}</span>
    {/if}
  </p>
</a>

<style>
  .device {
    display: flex;
    flex-direction: column;
    text-decoration: none;
    color: inherit;
  }
  .device:hover {
    border-color: var(--accent);
  }
  .values {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px 12px;
    margin: 12px 0 8px;
  }
  .values dt {
    font-size: 0.8rem;
    color: var(--muted);
  }
  .values dd {
    margin: 0;
    font-size: 1.4rem;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
  }
  .meta {
    margin: auto 0 0;
    gap: 4px;
  }
  .warn,
  .lqi.poor {
    color: var(--crit);
  }
  .lqi.fair {
    color: var(--warn);
  }
</style>
