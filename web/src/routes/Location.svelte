<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import DeviceCard from '../components/DeviceCard.svelte';
  import PanelEditor from '../components/PanelEditor.svelte';
  import { isShown, panelsOf } from '../lib/locationPanels';
  import { PANELS } from '../lib/panels';
  import { RANGES } from '../lib/ranges';
  import { router } from '../lib/router.svelte';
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
  let hours = $state(24);

  // A link to one panel (`#panel-heater`, from the dashboard) moves focus to it.
  $effect(() => {
    const target = router.hash;
    void id;
    if (!target.startsWith('#panel-')) return;
    void tick().then(() => document.getElementById(decodeURIComponent(target.slice(1)))?.focus());
  });
</script>

{#if !loc}
  <h1>Location not found</h1>
  <p><a href="/">Back to dashboard</a></p>
{:else}
  <p class="small"><a href="/">← Dashboard</a></p>
  <h1>{loc.name}</h1>

  {#if panels.length}
    <div class="row" role="group" aria-label="Time range">
      {#each RANGES as r (r.h)}
        <button
          aria-pressed={hours === r.h}
          class:primary={hours === r.h}
          onclick={() => (hours = r.h)}
        >
          {r.label}
        </button>
      {/each}
    </div>
  {/if}

  {#each panels as p (p.id)}
    <div id="panel-{p.id}" class="panel" tabindex="-1">
      {#if isShown(p)}
        {@const Kind = PANELS[p.kind]}
        <Kind panel={p} {hours} />
      {:else}
        <section aria-labelledby="unavailable-{p.id}">
          <h2 id="unavailable-{p.id}">{p.title}</h2>
          <p class="muted">This panel's device is unavailable.</p>
        </section>
      {/if}
    </div>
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
    <PanelEditor location={loc} {panels} />
  {/if}
{/if}

<style>
  .panel:focus-visible {
    outline: 3px solid var(--focus);
    outline-offset: 4px;
  }
</style>
