<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import PanelSummary from '../components/PanelSummary.svelte';
  import { dashboardGroups } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';

  // Locations in layout order, each with its panels and devices; devices without one go last.
  const groups = $derived(dashboardGroups(app.site?.locations ?? [], app.deviceList, app.panels));
</script>

<h1 class="sr-only">{app.site?.name ?? 'Dashboard'}: devices</h1>

{#if app.site && !groups.length}
  <div class="card">
    <h2>No devices yet</h2>
    <p>
      Devices appear here automatically once Zigbee2MQTT reports them. Pair a device, or start the
      simulator with <code>COMPOSE_PROFILES=dev</code>.
    </p>
  </div>
{/if}

{#each groups as g (g.loc?.id ?? '_none')}
  <section aria-labelledby="loc-{g.loc?.id ?? 'none'}">
    {#if g.loc}
      <h2 id="loc-{g.loc.id}">
        <a href="/locations/{encodeURIComponent(g.loc.id)}">{g.loc.name}</a>
      </h2>
    {:else}
      <h2 id="loc-none">Other devices</h2>
    {/if}
    {#if g.panels.length}
      <ul class="summaries">
        {#each g.panels as p (p.id)}
          <li><PanelSummary panel={p} /></li>
        {/each}
      </ul>
    {/if}
    {#if g.devices.length}
      <div class="grid">
        {#each g.devices as d (d.id)}
          <DeviceCard device={d} />
        {/each}
      </div>
    {/if}
  </section>
{/each}

<style>
  .summaries {
    list-style: none;
    padding: 0;
    margin: 0 0 var(--gap);
    display: grid;
    gap: 4px;
  }
  h2 a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
  }
  .summaries li :global(a) {
    display: inline-block;
    min-height: 44px;
    padding: 10px 0;
  }
</style>
