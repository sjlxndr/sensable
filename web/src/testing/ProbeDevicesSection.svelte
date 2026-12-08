<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Transport } from '../lib/types';

  let { transport }: { transport: Transport } = $props();
</script>

<section aria-labelledby="probe-section-{transport.kind}">
  <h2 id="probe-section-{transport.kind}">{transport.title} section</h2>
</section>
