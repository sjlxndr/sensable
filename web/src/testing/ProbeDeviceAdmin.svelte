<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Device } from '../lib/types';

  let { device, outcome = true }: { device: Device; outcome?: boolean } = $props();
</script>

<p>
  <button>Probe {device.label}</button>
  {#if outcome}<span>Probe outcome</span>{/if}
</p>
