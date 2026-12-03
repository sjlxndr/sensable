<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, send } from '../lib/api';
  import type { Device } from '../lib/types';

  let { device }: { device: Device } = $props();

  type Action = 'interview' | 'configure';
  const TEXT: Record<Action, { idle: string; busy: string; running: string; done: string }> = {
    interview: {
      idle: 'Re-interview',
      busy: 'Interviewing…',
      running: 'Re-interviewing',
      done: 'Re-interviewed',
    },
    configure: {
      idle: 'Reconfigure',
      busy: 'Reconfiguring…',
      running: 'Reconfiguring',
      done: 'Reconfigured',
    },
  };

  let busy = $state<Action | null>(null);
  let error = $state<string | null>(null);
  let status = $state('');
  const buttons = $state<Partial<Record<Action, HTMLButtonElement>>>({});

  async function run(action: Action): Promise<void> {
    const label = device.label;
    const url = `/devices/${encodeURIComponent(device.id)}/${action}`;
    error = null;
    status = '';
    busy = action;
    await tick();
    status = `${TEXT[action].running} ${label}…`;
    try {
      await send('POST', url);
      status = `${TEXT[action].done} ${label}.`;
    } catch (e) {
      status = '';
      error = e instanceof ApiError ? e.detail : String(e);
    }
    busy = null;
    await tick();
    buttons[action]?.focus();
  }
</script>

<div class="maintenance">
  <div class="row">
    {#each ['interview', 'configure'] as const as action (action)}
      <button bind:this={buttons[action]} onclick={() => run(action)} disabled={busy !== null}>
        {busy === action ? TEXT[action].busy : TEXT[action].idle}
      </button>
    {/each}
  </div>
  <p class="small muted">
    Re-interview asks the device what it is again; use it when the model or readings are missing.
    Reconfigure resends how often it reports; use it when it stops reporting.
  </p>
  {#if device.battery_powered}
    <p class="small">
      {device.label} runs on a battery and may be asleep: press its button just before you start.
    </p>
  {/if}
  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>
</div>

<style>
  .maintenance {
    display: grid;
    gap: 8px;
    margin-block: 8px;
  }
  .maintenance p {
    margin: 0;
  }
</style>
