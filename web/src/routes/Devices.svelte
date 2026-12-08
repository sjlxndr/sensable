<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Every device, and the admin's device sections (docs/specs/devices-page.md). -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import DeviceSettingsSwitch from '../components/DeviceSettingsSwitch.svelte';
  import SetupDevices from '../components/SetupDevices.svelte';
  import { app } from '../lib/state.svelte';

  const admin = $derived(app.has('admin'));
  const devices = $derived([...app.deviceList].sort((a, b) => a.label.localeCompare(b.label)));
</script>

<h1>Devices</h1>

<div class="sections">
  {#if admin}
    {#if app.site?.features.pairing}
      {#each app.enabledTransports as { entry, module } (entry.kind)}
        {#if module.DevicesSection && entry.capabilities.includes('pairing')}
          <module.DevicesSection transport={entry} />
        {/if}
      {/each}
    {/if}
    <SetupDevices />
  {/if}
  <section aria-labelledby="all-devices-heading">
    <h2 id="all-devices-heading">All devices</h2>
    {#if devices.length}
      <div class="grid">
        {#each devices as d (d.id)}
          <DeviceCard device={d} />
        {/each}
      </div>
    {:else if app.devicesLoaded}
      <p class="muted">No devices yet.</p>
    {/if}
  </section>
  {#if admin}<DeviceSettingsSwitch />{/if}
</div>

<style>
  .sections {
    display: grid;
    gap: 16px;
  }
</style>
