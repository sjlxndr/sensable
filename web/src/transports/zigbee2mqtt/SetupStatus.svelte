<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- A device's latest re-interview or reconfigure on its Set up devices row
     (docs/specs/maintenance-tracking.md, Behavior 15 and 16). -->
<script lang="ts">
  import { app } from '../../lib/state.svelte';
  import type { Device } from '../../lib/types';
  import { GRACE_MS, latestRequest, rowLine } from './maintenance';
  import { zigbee2mqtt } from './store.svelte';

  let { device, announce }: { device: Device; announce: (text: string) => Promise<void> } =
    $props();

  const request = $derived(latestRequest(zigbee2mqtt.maintenance, device.id));

  // A pending request becomes "No word from Sensable" once `now` is past its deadline and the grace.
  let now = $state(Date.now());
  // Not reactive: the effect below writes it, and must not re-run because it did.
  // eslint-disable-next-line svelte/prefer-svelte-reactivity
  const heldPending = new Set<string>();
  $effect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];
    for (const r of Object.values(zigbee2mqtt.maintenance)) {
      if (r.device !== device.id) continue;
      if (r.status === 'pending') {
        heldPending.add(r.id);
        const due = Date.parse(r.deadline!) + GRACE_MS - Date.now();
        if (due <= 0) now = Date.now();
        else
          timers.push(
            setTimeout(async () => {
              await zigbee2mqtt.load();
              now = Date.now();
            }, due),
          );
      } else if (heldPending.delete(r.id)) {
        void announce(`${device.label}: ${rowLine(r, Date.now(), app.appName)}`);
      }
    }
    return () => timers.forEach(clearTimeout);
  });
</script>

{#if request}<br /><span class="small">{rowLine(request, now, app.appName)}</span>{/if}
