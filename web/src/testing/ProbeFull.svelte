<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { ShownPanel } from '../lib/locationPanels';

  let { panel, hours }: { panel: ShownPanel; hours: number } = $props();
</script>

<section aria-labelledby="probe-{panel.id}">
  <h2 id="probe-{panel.id}">{panel.title}</h2>
  <p>Probe drawing over {hours} hours</p>
</section>
