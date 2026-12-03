<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { DESIGNATION_TYPES } from '../designations/registry';
  import { send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { router } from '../lib/router.svelte';
  import { app } from '../lib/state.svelte';
  import type { Designation, Device } from '../lib/types';
  import Confirm from './Confirm.svelte';

  let {
    device,
    onhidden,
  }: {
    device: Device;
    /** Called with the device's label after hiding it, in place of going home. */
    onhidden?: (label: string) => void;
  } = $props();

  const base = $derived(`/devices/${encodeURIComponent(device.id)}`);

  let busy = $state(false);
  let status = $state('');
  let hideError = $state<string | null>(null);
  let staleError = $state<string | null>(null);
  let designationError = $state<string | null>(null);
  let hideConfirm = $state<Confirm>();

  // Every reload of the device list replaces `device`. The stale-after and designation fields
  // follow it through a string, which only changes when the stored value does, so a reload that
  // keeps the stored value leaves an edit in progress, and one that changes it resets the field.
  const storedStale = $derived(device.stale_after ?? '');
  let stale = $derived(storedStale);
  const types = Object.values(DESIGNATION_TYPES);
  // The designation fields' string holds the stored designation and the first type's empty value
  // for the device.
  const stored = $derived(
    types.length
      ? JSON.stringify({ d: device.designation, empty: types[0]!.empty(device) })
      : 'null',
  );
  const held = $derived(JSON.parse(stored) as { d: Designation | null; empty: unknown } | null);
  let kind = $derived(held?.d?.kind ?? types[0]?.kind ?? '');
  let working = $derived.by(() => {
    const w = $state(held?.d ? DESIGNATION_TYPES[held.d.kind]!.edit(held.d) : held?.empty);
    return w;
  });
  const type = $derived(DESIGNATION_TYPES[kind]);

  /** A type picked in the editor starts from its own empty value. */
  function pickKind(): void {
    const w = $state(DESIGNATION_TYPES[kind]!.empty(device));
    working = w;
  }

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
    if (onhidden) {
      onhidden(name);
      return;
    }
    router.go('/');
    app.notice = { path: '/', text: `${name} is hidden. Unhide it from Administration.` };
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
      () => send('PATCH', `${base}/settings`, { designation: type!.write(working) }),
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

  {#if type}
    <form class="grid-form" onsubmit={saveDesignation} aria-labelledby="designation-heading">
      <h4 id="designation-heading">Designation</h4>
      <p class="small muted">{type.hint}</p>
      <label for="designation-kind">Designation kind</label>
      <select id="designation-kind" bind:value={kind} onchange={pickKind}>
        {#each types as t (t.kind)}
          <option value={t.kind}>{t.label}</option>
        {/each}
      </select>
      <type.Fields
        {device}
        bind:working
        describedby={designationError ? 'designation-error' : undefined}
      />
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
  {/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={hideConfirm}
    id="hide-device"
    title="Hide {device.label}?"
    action="Hide"
    onconfirm={hide}
  >
    <p>It leaves the dashboard and raises no alerts while hidden. Unhide it from Administration.</p>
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
