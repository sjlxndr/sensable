<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { ProbeWorking } from './probes';

  let { working = $bindable(), busy }: { working: ProbeWorking; adding: boolean; busy: boolean } =
    $props();
</script>

<label for="probe-value">Probe value</label>
<input id="probe-value" bind:value={working.value} disabled={busy} />
