<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { ShownPanel } from '../lib/locationPanels';

  let { panel, hours, level = 2 }: { panel: ShownPanel; hours: number; level?: 2 | 3 } = $props();
</script>

<section aria-labelledby="probe-{panel.id}">
  <svelte:element this={`h${level}`} id="probe-{panel.id}">{panel.title}</svelte:element>
  <p>Probe drawing over {hours} hours</p>
</section>
