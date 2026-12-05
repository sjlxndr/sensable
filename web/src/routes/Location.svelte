<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import PanelView from '../components/PanelView.svelte';
  import TimeRange from '../components/TimeRange.svelte';
  import { panelsOf } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';

  let { id }: { id: string } = $props();

  const loc = $derived(app.site?.locations.find((l) => l.id === id));
  const panels = $derived(panelsOf(app.panels, id));
  const devices = $derived(
    app.deviceList
      .filter((d) => d.location?.id === id)
      .sort((a, b) => a.label.localeCompare(b.label)),
  );
  const editor = $derived(app.has('admin') && app.site?.device_settings_source === 'database');
  const hours = $derived(app.rangeHours);
</script>

{#if !loc}
  <h1>Location not found</h1>
  <p><a href="/">Back to dashboard</a></p>
{:else}
  <p class="small"><a href="/">← Dashboard</a></p>
  <h1>{loc.name}</h1>

  {#if panels.length}
    <TimeRange />
  {/if}

  {#each panels as p (p.id)}
    <PanelView panel={p} {hours} />
  {/each}

  <section aria-labelledby="devices-heading">
    <h2 id="devices-heading">Devices</h2>
    {#if devices.length}
      <div class="grid">
        {#each devices as d (d.id)}
          <DeviceCard device={d} />
        {/each}
      </div>
    {:else}
      <p class="muted">No devices in this location.</p>
    {/if}
  </section>

  {#if editor}
    <p><a href="/admin?location={encodeURIComponent(loc.id)}">Edit panels</a></p>
  {/if}
{/if}
