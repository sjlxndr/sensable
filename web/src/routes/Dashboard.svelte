<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import { app } from '../lib/state.svelte';
  import type { Device, Location } from '../lib/types';

  // Group by location in config order; devices without one go last.
  const groups = $derived.by(() => {
    const locs: (Location | null)[] = [...(app.site?.locations ?? []), null];
    const out: { loc: Location | null; devices: Device[] }[] = [];
    for (const loc of locs) {
      const devices = app.deviceList
        .filter((d) => (d.location?.id ?? null) === (loc?.id ?? null))
        .sort((a, b) => a.label.localeCompare(b.label));
      if (devices.length) out.push({ loc, devices });
    }
    return out;
  });
</script>

<h1 class="sr-only">{app.site?.name ?? 'Dashboard'}: devices</h1>

{#if app.site && !app.deviceList.length}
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
    <h2 id="loc-{g.loc?.id ?? 'none'}">{g.loc?.name ?? 'Other devices'}</h2>
    <div class="grid">
      {#each g.devices as d (d.id)}
        <DeviceCard device={d} />
      {/each}
    </div>
  </section>
{/each}
