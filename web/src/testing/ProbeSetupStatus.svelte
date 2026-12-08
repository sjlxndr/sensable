<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Device } from '../lib/types';

  let { device, announce }: { device: Device; announce: (text: string) => Promise<void> } =
    $props();
</script>

<br /><span class="small">Probe status of {device.label}</span>
<button onclick={() => announce(`${device.label}: probed`)}>Announce {device.label}</button>
