<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { send } from '../lib/api';
  import { designationProperties, propertyText, refusal } from '../lib/deviceSettings';
  import { router } from '../lib/router.svelte';
  import { app } from '../lib/state.svelte';
  import type { Designation, Device } from '../lib/types';
  import Confirm from './Confirm.svelte';

  let { device }: { device: Device } = $props();

  const base = $derived(`/devices/${encodeURIComponent(device.id)}`);

  let busy = $state(false);
  let status = $state('');
  let hideError = $state<string | null>(null);
  let staleError = $state<string | null>(null);
  let designationError = $state<string | null>(null);
  let hideConfirm = $state<Confirm>();

  // Follows the device until edited; a reload after a save resets it to the stored value.
  let stale = $derived(device.stale_after ?? '');
  const choices = $derived(designationProperties(device));
  // Every reload of the device list replaces `device`. The designation fields follow it through
  // a string, which only changes when the stored designation or the default property does, so
  // a reload that keeps both leaves an edit in progress.
  const stored = $derived(
    JSON.stringify({ d: device.designation, first: choices[0]?.property ?? '' }),
  );
  const held = $derived(JSON.parse(stored) as { d: Designation | null; first: string });
  let kind = $derived<Designation['kind']>(held.d?.kind ?? 'powered_appliance');
  let name = $derived(held.d?.name ?? '');
  let property = $derived(held.d?.property ?? held.first);
  let above = $derived<number | null>(held.d?.above ?? 0);
  const unit = $derived(choices.find((p) => p.property === property)?.unit);
  const binary = $derived(choices.find((p) => p.property === property)?.type === 'binary');

  /** Runs a write and reloads; answers whether it succeeded, putting a refusal in `fail`. */
  async function run(
    fn: () => Promise<unknown>,
    done: string,
    fail: (msg: string | null) => void,
  ): Promise<boolean> {
    busy = true;
    fail(null);
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      await fn();
      await app.reloadSite();
      status = done;
      return true;
    } catch (e) {
      fail(refusal(e));
      return false;
    } finally {
      busy = false;
    }
  }

  async function hide(): Promise<void> {
    const name = device.label;
    const ok = await run(
      () => send('PATCH', `${base}/settings`, { hidden: true }),
      '',
      (m) => (hideError = m),
    );
    if (!ok) return;
    router.go('/');
    app.notice = { path: '/', text: `${name} is hidden. Unhide it from Settings.` };
    await tick();
    document.getElementById('content')?.focus();
  }

  async function saveStale(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const value = stale.trim() || null;
    await run(
      () => send('PATCH', `${base}/settings`, { stale_after: value }),
      value ? `Stale after set to ${value}.` : 'Stale after uses the site default.',
      (m) => (staleError = m),
    );
  }

  async function saveDesignation(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    await run(
      () => send('PATCH', `${base}/settings`, { designation: { kind, name, property, above } }),
      'Designation saved.',
      (m) => (designationError = m),
    );
  }

  async function removeDesignation(): Promise<void> {
    await run(
      () => send('PATCH', `${base}/settings`, { designation: null }),
      'Designation removed.',
      (m) => (designationError = m),
    );
  }
</script>

<div class="settings">
  <h3>Settings</h3>
  <p>
    <button disabled={busy} onclick={() => hideConfirm?.open()}>Hide device</button>
  </p>
  {#if hideError}<div class="banner crit" role="alert">{hideError}</div>{/if}

  <form class="grid-form" onsubmit={saveStale}>
    <label for="stale-after">Stale after</label>
    <input
      id="stale-after"
      bind:value={stale}
      autocomplete="off"
      placeholder={app.site?.stale_after_default ?? ''}
      aria-describedby="stale-after-hint{staleError ? ' stale-after-error' : ''}"
    />
    <span id="stale-after-hint" class="small muted">
      For example 30m, 2h or 1d. Blank uses the site default:
      {app.site?.stale_after_default ?? 'none'}.
    </span>
    <button type="submit" disabled={busy}>Save stale after</button>
  </form>
  {#if staleError}<div id="stale-after-error" class="banner crit" role="alert">
      {staleError}
    </div>{/if}

  <form class="grid-form" onsubmit={saveDesignation} aria-labelledby="designation-heading">
    <h4 id="designation-heading">Designation</h4>
    <p class="small muted">
      What this device powers, named on charts that shade its running periods.
    </p>
    <label for="designation-kind">Designation kind</label>
    <select id="designation-kind" bind:value={kind}>
      <option value="powered_appliance">Powered appliance</option>
    </select>
    <label for="designation-name">Appliance name</label>
    <input
      id="designation-name"
      bind:value={name}
      maxlength="60"
      autocomplete="off"
      aria-describedby={designationError ? 'designation-error' : undefined}
    />
    <label for="designation-property">Appliance property</label>
    <select id="designation-property" bind:value={property}>
      {#each choices as p (p.property)}
        <option value={p.property}>{propertyText(p)}</option>
      {/each}
    </select>
    <label for="designation-above">
      Running above{#if unit}&nbsp;({unit}){/if}
    </label>
    <input
      id="designation-above"
      type="number"
      step="any"
      bind:value={above}
      aria-describedby={binary ? 'designation-above-hint' : undefined}
    />
    {#if binary}
      <span id="designation-above-hint" class="small muted">On is 1 and off is 0.</span>
    {/if}
    <span class="row">
      <button type="submit" disabled={busy}>Save designation</button>
      {#if device.designation}
        <button type="button" disabled={busy} onclick={removeDesignation}>
          Remove designation
        </button>
      {/if}
    </span>
  </form>
  {#if designationError}<div id="designation-error" class="banner crit" role="alert">
      {designationError}
    </div>{/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={hideConfirm}
    id="hide-device"
    title="Hide {device.label}?"
    action="Hide"
    onconfirm={hide}
  >
    <p>It leaves the dashboard and raises no alerts while hidden. Unhide it from Settings.</p>
  </Confirm>
</div>

<style>
  .grid-form {
    display: grid;
    gap: 6px;
    max-width: 28rem;
    margin-bottom: 12px;
  }
</style>
