<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, send } from '../../lib/api';
  import type { Device } from '../../lib/types';
  import { latestRequest, mergeRequest, outcomeLine, type MaintenanceRequest } from './maintenance';
  import { zigbee2mqtt } from './store.svelte';

  // `outcome`: false where something else shows how the request ended (the Set up devices row).
  let { device, outcome = true }: { device: Device; outcome?: boolean } = $props();

  type Action = 'interview' | 'configure';
  const TEXT: Record<Action, { idle: string; busy: string }> = {
    interview: { idle: 'Re-interview', busy: 'Interviewing…' },
    configure: { idle: 'Reconfigure', busy: 'Reconfiguring…' },
  };

  let busy = $state<Action | null>(null);
  let error = $state<string | null>(null);
  const buttons = $state<Partial<Record<Action, HTMLButtonElement>>>({});

  const status = $derived.by(() => {
    const r = outcome ? latestRequest(zigbee2mqtt.maintenance, device.id) : undefined;
    return (r && outcomeLine(r, device.label)) ?? '';
  });

  async function run(action: Action): Promise<void> {
    const url = `/transports/zigbee2mqtt/devices/${encodeURIComponent(device.id)}/${action}`;
    error = null;
    busy = action;
    try {
      const r = await send<MaintenanceRequest>('POST', url);
      zigbee2mqtt.maintenance[r.id] = mergeRequest(zigbee2mqtt.maintenance[r.id], r);
    } catch (e) {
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
