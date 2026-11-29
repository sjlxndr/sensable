<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { ApiError, send } from '../lib/api';
  import { app } from '../lib/state.svelte';
  import type { Device } from '../lib/types';

  let { device }: { device: Device } = $props();

  let busy = $state(false);
  let error = $state<string | null>(null);
  let status = $state('');

  async function change(e: Event): Promise<void> {
    const select = e.currentTarget as HTMLSelectElement;
    const location = select.value || null;
    busy = true;
    error = null;
    status = '';
    try {
      const d = await send<Device>('PUT', `/devices/${encodeURIComponent(device.id)}/location`, {
        location,
      });
      app.devices[d.id] = d;
      status = d.location ? `Moved to ${d.location.name}.` : 'No location.';
    } catch (err) {
      error = err instanceof ApiError ? err.detail : String(err);
      select.value = device.location?.id ?? '';
    } finally {
      busy = false;
      select.focus();
    }
  }
</script>

<p class="row">
  <label for="device-location">Location</label>
  <select
    id="device-location"
    value={device.location?.id ?? ''}
    disabled={busy}
    onchange={change}
    aria-describedby={error ? 'device-location-error' : undefined}
  >
    <option value="">None</option>
    {#each app.site?.locations ?? [] as l (l.id)}
      <option value={l.id}>{l.name}</option>
    {/each}
  </select>
</p>
{#if error}<div id="device-location-error" class="banner crit" role="alert">{error}</div>{/if}
<p class="small" role="status">{status}</p>
