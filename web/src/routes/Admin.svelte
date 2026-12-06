<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import AlertsAdmin from '../components/AlertsAdmin.svelte';
  import DeviceSettingsSwitch from '../components/DeviceSettingsSwitch.svelte';
  import Features from '../components/Features.svelte';
  import SiteSettings from '../components/SiteSettings.svelte';
  import Locations from '../components/Locations.svelte';
  import Pairing from '../components/Pairing.svelte';
  import PanelEditor from '../components/PanelEditor.svelte';
  import SetupDevices from '../components/SetupDevices.svelte';
  import UnplacedPanels from '../components/UnplacedPanels.svelte';
  import Users from '../components/Users.svelte';
  import { app } from '../lib/state.svelte';

  // Read once: the select does not write it back (docs/specs/admin-page.md, "Start").
  const start = new URLSearchParams(window.location.search).get('location');
</script>

<h1>Administration</h1>

{#if app.me && !app.has('admin')}
  <p>Administration is for admins.</p>
{:else if app.me}
  <div class="sections">
    {#if app.site?.features.pairing}<Pairing />{/if}
    <SetupDevices />
    <PanelEditor {start} />
    <UnplacedPanels />
    <DeviceSettingsSwitch />
    <Features />
    <Users />
    <AlertsAdmin />
    <SiteSettings />
    <Locations />
  </div>
{/if}

<style>
  .sections {
    display: grid;
    gap: 16px;
  }
</style>
