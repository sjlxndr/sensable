<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The device page's Firmware section (docs/specs/firmware-updates.md, Behaviors 20 and 21). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, send } from '../lib/api';
  import {
    confirmText,
    latestRequest,
    stateText,
    statusLine,
    type FirmwareRequest,
  } from '../lib/firmware';
  import { app } from '../lib/state.svelte';
  import type { Device } from '../lib/types';

  let { device }: { device: Device } = $props();

  const status = $derived(device.firmware ?? null);
  const admin = $derived(app.has('admin'));
  const shown = $derived(app.can(device, 'firmware') && (status !== null || admin));
  const controls = $derived(admin && !!app.site?.features.firmware);
  const latest = $derived(latestRequest(app.firmwareRequests, device.id));
  const path = $derived(`/devices/${encodeURIComponent(device.id)}/firmware`);
  const https = $derived(!!status?.source?.startsWith('https://'));

  let posting = $state(false);
  let error = $state<string | null>(null);
  const busy = $derived(posting || latest?.status === 'pending');

  let dialog = $state<HTMLDialogElement>();
  let cancel = $state<HTMLButtonElement>();
  let opener = $state<HTMLButtonElement>();
  let line = $state<HTMLElement>();
  let confirming = $state<string | null>(null);
  let sent = false;

  async function post(action: 'check' | 'update'): Promise<boolean> {
    posting = true;
    error = null;
    try {
      const r = await send<FirmwareRequest>('POST', `${path}/${action}`);
      app.holdFirmwareRequest(r);
      return true;
    } catch (e) {
      error = e instanceof ApiError ? e.detail : String(e);
      return false;
    } finally {
      posting = false;
    }
  }

  function ask(): void {
    if (!status) return;
    sent = false;
    confirming = confirmText(device.label, status);
    dialog?.showModal();
    cancel?.focus();
  }

  async function update(): Promise<void> {
    // A second click can arrive before the disabled state lands.
    if (posting) return;
    await post('update');
    sent = true;
    dialog?.close();
    await tick();
    line?.focus();
  }

  async function closed(): Promise<void> {
    if (posting) return;
    confirming = null;
    await tick();
    if (sent) return;
    if (opener?.isConnected && !opener.disabled) opener.focus();
    else line?.focus();
  }
</script>

{#if shown}
  <section aria-labelledby="fw">
    <h2 id="fw">Firmware</h2>
    {#if status}
      <dl>
        <dt>Installed</dt>
        <dd>{status.installed ?? '—'}</dd>
        {#if status.available !== null}
          <dt>Available</dt>
          <dd>{status.available}</dd>
        {/if}
        <dt>State</dt>
        <dd>{stateText(status)}</dd>
        {#if status.notes !== null}
          <dt>Release notes</dt>
          <dd class="notes">{status.notes}</dd>
        {/if}
        {#if status.source !== null}
          <dt>Source</dt>
          <dd class="source">
            {#if https}<a href={status.source} rel="noreferrer noopener" target="_blank">
                {status.source}
              </a>{:else}{status.source}{/if}
          </dd>
        {/if}
      </dl>
    {:else}
      <p class="muted">This device has reported no firmware information.</p>
    {/if}
    {#if controls}
      <div class="row">
        <button disabled={busy} onclick={() => post('check')}>Check for update</button>
        {#if status?.state === 'available'}
          <button bind:this={opener} disabled={busy} onclick={ask}>Update firmware</button>
        {/if}
      </div>
      <p bind:this={line} role="status" tabindex="-1">{latest ? statusLine(latest) : ''}</p>
      {#if error}<p class="error" role="alert">{error}</p>{/if}
      <dialog bind:this={dialog} aria-labelledby="fw-confirm-heading" onclose={closed}>
        <h3 id="fw-confirm-heading">Update firmware</h3>
        {#if confirming}<p>{confirming}</p>{/if}
        <div class="row">
          <button class="primary" disabled={posting} onclick={update}>Update</button>
          <button bind:this={cancel} disabled={posting} onclick={() => dialog?.close()}>
            Cancel
          </button>
        </div>
      </dialog>
    {/if}
  </section>
{/if}

<style>
  /* The header's status pill links here; below 900px nothing else keeps a scroll target clear of
     the sticky top bar, whose height includes the top safe-area inset. */
  @media (width < 900px) {
    h2 {
      scroll-margin-top: calc(64px + env(safe-area-inset-top));
    }
  }
  dl {
    display: grid;
    grid-template-columns: max-content 1fr;
    gap: 0.25rem 1rem;
  }
  dd {
    margin: 0;
  }
  .notes {
    white-space: pre-line;
  }
  .source {
    overflow-wrap: anywhere;
  }
  dialog {
    max-width: 32rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    color: var(--text);
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.4);
  }
</style>
