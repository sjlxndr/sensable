<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { setupReasons } from '../lib/setup';
  import { app } from '../lib/state.svelte';
  import DeviceLocation from './DeviceLocation.svelte';
  import DeviceMaintenance from './DeviceMaintenance.svelte';
  import DeviceSettings from './DeviceSettings.svelte';
  import RenameDevice from './RenameDevice.svelte';

  let openId = $state<string | null>(null);
  let status = $state('');
  let heading = $state<HTMLHeadingElement>();
  let panelHeading = $state<HTMLHeadingElement>();
  const openers: Record<string, HTMLButtonElement> = {};

  const locationsManaged = $derived(app.site?.locations_source === 'database');
  const settingsManaged = $derived(app.site?.device_settings_source === 'database');
  // The open device keeps its row after it is set up, until its panel closes.
  const rows = $derived(
    app.deviceList
      .map((d) => ({ d, reasons: setupReasons(d, locationsManaged) }))
      .filter(({ d, reasons }) => reasons.length || (d.id === openId && d.in_catalog)),
  );

  // A rename can move a row; a browser blurs a control whose row moves, so it is focused again.
  let focused: Element | null = null;
  $effect.pre(() => {
    void rows;
    focused = document.activeElement;
  });
  $effect(() => {
    void rows;
    if (focused instanceof HTMLElement && focused.isConnected && focused !== document.activeElement)
      focused.focus();
  });

  // A device that leaves the device list, or that Zigbee2MQTT stops listing, closes its panel.
  $effect(() => {
    if (openId && !app.devices[openId]?.in_catalog) {
      openId = null;
      heading!.focus();
    }
  });

  async function open(id: string): Promise<void> {
    openId = id;
    await tick();
    panelHeading!.focus();
  }

  async function done(): Promise<void> {
    const d = app.devices[openId!]!;
    openId = null;
    if (setupReasons(d, locationsManaged).length) {
      await tick();
      openers[d.id]!.focus();
      return;
    }
    await announce(`${d.label} is set up.`);
    heading!.focus();
  }

  async function hidden(label: string): Promise<void> {
    openId = null;
    await announce(`${label} is hidden. Unhide it under Device settings.`);
    heading!.focus();
  }

  /** A repeated message must change the live region's text to be announced again. */
  async function announce(text: string): Promise<void> {
    status = '';
    await tick();
    status = text;
    await tick();
  }
</script>

<section class="card" aria-labelledby="setup-heading">
  <h2 id="setup-heading" tabindex="-1" bind:this={heading}>Set up devices</h2>
  {#if app.devicesLoaded}
    {#if rows.length}
      <ul class="devices">
        {#each rows as { d, reasons } (d.id)}
          <li>
            <div class="row spread">
              <span>
                {d.label}
                {#if d.vendor || d.model}<br /><span class="small muted">
                    {[d.vendor, d.model].filter(Boolean).join(' ')}
                  </span>{/if}
                {#if reasons.length}<br /><span class="small">{reasons.join(', ')}</span>{/if}
              </span>
              <button bind:this={openers[d.id]} onclick={() => open(d.id)}>
                Set up {d.label}
              </button>
            </div>
            {#if openId === d.id}
              <section class="panel" aria-labelledby="setup-panel-heading">
                <h3 id="setup-panel-heading" tabindex="-1" bind:this={panelHeading}>
                  Set up {d.label}
                </h3>
                {#if locationsManaged}<DeviceLocation device={d} />{/if}
                <RenameDevice device={d} />
                <DeviceMaintenance device={d} />
                {#if settingsManaged}<DeviceSettings device={d} onhidden={hidden} />{/if}
                <p class="row">
                  <a href="/devices/{encodeURIComponent(d.id)}">Open {d.label}'s page</a>
                  <button class="primary" onclick={done}>Done</button>
                </p>
              </section>
            {/if}
          </li>
        {/each}
      </ul>
    {:else}
      <p>Every device is set up.</p>
    {/if}
  {/if}
  <p class="small" role="status">{status}</p>
</section>

<style>
  .devices {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .panel {
    border-left: 3px solid var(--border);
    margin-top: 8px;
    padding-left: 12px;
  }
</style>
