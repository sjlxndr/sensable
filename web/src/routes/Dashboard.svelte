<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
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
  h2 a {
    display: inline-flex;
    align-items: center;
    min-height: 44px;
  }
</style>
