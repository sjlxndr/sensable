<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import PanelView from '../components/PanelView.svelte';
  import TimeRange from '../components/TimeRange.svelte';
  import { dashboardGroups, panelsOf } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';

  // The home panels first; then locations in layout order, each with its panels or, when it has
  // none, its devices; devices without a location last (docs/specs/home-panels.md).
  const home = $derived(panelsOf(app.panels, null));
  const groups = $derived(dashboardGroups(app.site?.locations ?? [], app.deviceList, app.panels));
  const drawsPanels = $derived(home.length > 0 || groups.some((g) => g.panels.length > 0));
  const hours = $derived(app.rangeHours);
</script>

<h1 class="sr-only">{app.site?.name ?? 'Dashboard'}: home</h1>

{#if drawsPanels}
  <TimeRange />
{/if}

{#if app.site && !home.length && !groups.length}
  <div class="card">
    <h2>No devices yet</h2>
    <p>
      Devices appear here automatically once Zigbee2MQTT reports them. Pair a device, or start the
      simulator with <code>COMPOSE_PROFILES=dev</code>.
    </p>
  </div>
{/if}

{#each home as p (p.id)}
  <PanelView panel={p} {hours} />
{/each}

{#each groups as g (g.loc?.id ?? '_none')}
  <section aria-labelledby="loc-{g.loc?.id ?? 'none'}">
    {#if g.loc}
      <h2 id="loc-{g.loc.id}">
        <a href="/locations/{encodeURIComponent(g.loc.id)}">{g.loc.name}</a>
      </h2>
    {:else}
      <h2 id="loc-none">Other devices</h2>
    {/if}
    {#each g.panels as p (p.id)}
      <PanelView panel={p} {hours} level={3} />
    {/each}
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
