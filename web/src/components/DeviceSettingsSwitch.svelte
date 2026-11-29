<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type { DeviceSettingsImport, HiddenDevice } from '../lib/types';
  import Confirm from './Confirm.svelte';

  const managed = $derived(app.site?.device_settings_source === 'database');
  const count = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`;

  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let preview = $state<DeviceSettingsImport | null>(null);
  let confirm = $state<Confirm>();
  let hidden = $state<HiddenDevice[]>([]);
  let heading = $state<HTMLHeadingElement>();

  $effect(() => {
    void app.site; // reloaded after every settings change
    if (!managed) return;
    get<HiddenDevice[]>('/device-settings/hidden')
      .then((h) => (hidden = h))
      .catch((e) => (error = refusal(e)));
  });

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<DeviceSettingsImport>('/device-settings/import');
      await tick();
      confirm?.open();
    } catch (e) {
      error = refusal(e);
    }
  }

  async function run(fn: () => Promise<unknown>, done: string): Promise<boolean> {
    busy = true;
    error = null;
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      await fn();
      await app.reloadSite();
      status = done;
      return true;
    } catch (e) {
      error = refusal(e);
      return false;
    } finally {
      busy = false;
    }
  }

  async function doSwitch(): Promise<void> {
    await run(
      () => send('POST', '/device-settings/import'),
      'Device settings are managed in zbui now.',
    );
    heading?.focus();
  }

  async function unhide(d: HiddenDevice): Promise<void> {
    await run(
      () => send('PATCH', `/devices/${encodeURIComponent(d.id)}/settings`, { hidden: false }),
      `${d.label} is shown again.`,
    );
    await tick();
    heading?.focus();
  }
</script>

<section class="card" aria-labelledby="device-settings-heading">
  <h2 id="device-settings-heading" tabindex="-1" bind:this={heading}>Device settings</h2>
  {#if managed}
    <p class="small muted">
      Hidden devices and stale-after are managed here and on each device's page, and panels on each
      location's page. The <code>panels</code> list and the <code>hidden</code> and
      <code>stale_after</code> keys under <code>devices</code> in config/zbui.yaml no longer set them.
    </p>
    <h3>Hidden devices</h3>
    <ul class="hidden">
      {#each hidden as d (d.id)}
        <li class="row spread">
          <span>{d.label}</span>
          <button aria-label="Unhide {d.label}" disabled={busy} onclick={() => unhide(d)}>
            Unhide
          </button>
        </li>
      {:else}
        <li class="muted">No hidden devices.</li>
      {/each}
    </ul>
  {:else}
    <p class="small muted">
      Panels, hidden devices and stale-after come from config/zbui.yaml. Manage them in zbui instead
      to add and edit panels on each location's page, and to hide devices and set stale-after from
      each device's page.
    </p>
    <p>
      <button disabled={busy} onclick={openSwitch}>Manage device settings in zbui</button>
    </p>
  {/if}

  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={confirm}
    id="device-settings-switch"
    title="Manage device settings in zbui"
    action={preview && !preview.invalid.length ? 'Switch' : undefined}
    onconfirm={doSwitch}
  >
    {#if preview}
      {#if preview.invalid.length}
        <p>
          config/zbui.yaml holds settings zbui would refuse. Fix these, run
          <code>./zbui up</code>, and try again:
        </p>
        <ul>
          {#each preview.invalid as x (x)}<li><code>{x}</code></li>{/each}
        </ul>
      {:else}
        <p>
          This copies the settings of {count(preview.devices, 'device')}, with
          {count(preview.panels, 'panel')}, from config/zbui.yaml into zbui's database. From then on
          zbui sets panels, hidden devices and stale-after, and editing the file no longer changes
          them.
        </p>
        <p><strong>This is one-way: there is no switch back to the file.</strong></p>
      {/if}
      {#if preview.unresolved.length}
        <p>
          These entries are not copied, because their device matches no paired device, or another
          key for the same device wins:
        </p>
        <ul>
          {#each preview.unresolved as key (key)}<li><code>{key}</code></li>{/each}
        </ul>
      {/if}
      {#if preview.unresolved_optional.length}
        <p>
          These panels are copied without their compare series, because its device is unknown or
          hidden:
        </p>
        <ul>
          {#each preview.unresolved_optional as key (key)}<li><code>{key}</code></li>{/each}
        </ul>
      {/if}
    {/if}
  </Confirm>
</section>

<style>
  .hidden {
    list-style: none;
    padding: 0;
    margin: 0 0 12px;
    display: grid;
    gap: 6px;
  }
</style>
