<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, get, send } from '../lib/api';
  import { app } from '../lib/state.svelte';
  import type { Device, DeviceName } from '../lib/types';

  let { device }: { device: Device } = $props();

  let open = $state(false);
  let info = $state<DeviceName | null>(null);
  let name = $state('');
  let busy = $state(false);
  let error = $state<string | null>(null);
  let invalid = $state(false);
  let status = $state('');
  let input = $state<HTMLInputElement>();
  let opener = $state<HTMLButtonElement>();

  const url = $derived(`/devices/${encodeURIComponent(device.id)}/name`);
  // Shown only while the owning transport is enabled and has `rename`.
  const title = $derived(app.transportOf(device)!.title);
  const detail = (e: unknown) => (e instanceof ApiError ? e.detail : String(e));

  async function show(): Promise<void> {
    error = null;
    invalid = false;
    status = '';
    info = null;
    name = device.friendly_name;
    open = true;
    await tick();
    input?.focus();
    input?.select();
    try {
      info = await get<DeviceName>(url);
    } catch (e) {
      error = detail(e);
    }
  }

  async function close(): Promise<void> {
    open = false;
    await tick();
    opener?.focus();
  }

  async function submit(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    busy = true;
    error = null;
    invalid = false;
    try {
      const r = await send<{ from: string; to: string }>('PUT', url, { name });
      status = `Renamed to ${r.to}.`;
      busy = false;
      await close();
    } catch (err) {
      error = detail(err);
      invalid = err instanceof ApiError && err.status === 422;
      busy = false;
      input?.focus();
    }
  }

  function onkeydown(e: KeyboardEvent): void {
    if (open && e.key === 'Escape' && !busy) void close();
  }
</script>

<svelte:window {onkeydown} />

{#if open}
  <form class="rename" onsubmit={submit} aria-labelledby="rename-heading">
    <h3 id="rename-heading">Rename in {title}</h3>
    <label for="rename-name">New name</label>
    <input
      id="rename-name"
      bind:this={input}
      bind:value={name}
      maxlength="255"
      autocomplete="off"
      spellcheck="false"
      aria-describedby={error ? 'rename-help rename-error' : 'rename-help'}
      aria-invalid={invalid ? 'true' : undefined}
    />
    <p id="rename-help" class="small muted">
      The name changes in {title}, so anything else that uses the old name there stops getting
      updates. History stays with the device.
    </p>
    {#if info?.name_refs.length}
      <div class="banner warn">
        <strong>
          These config/sensable.yaml entries and alert rules use the current name and will stop
          matching:
        </strong>
        <ul>
          {#each info.name_refs as ref (ref)}<li><code>{ref}</code></li>{/each}
        </ul>
      </div>
    {/if}
    {#if info?.id_label}
      <p class="small">
        After the rename, {app.appName} shows this device as <strong>{info.id_label}</strong>.
      </p>
    {/if}
    {#if error}<div id="rename-error" class="banner crit" role="alert">{error}</div>{/if}
    <div class="row">
      <button class="primary" type="submit" disabled={busy}>
        {busy ? 'Renaming…' : 'Rename'}
      </button>
      <button type="button" onclick={close} disabled={busy}>Cancel</button>
    </div>
  </form>
{:else}
  <p><button bind:this={opener} onclick={show}>Rename</button></p>
{/if}
<p class="small" role="status">{status}</p>

<style>
  .rename {
    display: grid;
    gap: 8px;
    margin-top: 12px;
  }
  .rename h3 {
    margin: 0;
  }
  .rename ul {
    margin: 4px 0 0;
    color: var(--text);
  }
</style>
