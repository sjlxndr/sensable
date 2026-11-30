<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { Device } from '../lib/types';
  import type { ProbeTypeWorking } from './probes';

  let {
    working = $bindable(),
    describedby,
  }: { device: Device; working: ProbeTypeWorking; describedby?: string } = $props();
</script>

<label for="probe-name">Probe name</label>
<input id="probe-name" bind:value={working.name} aria-describedby={describedby} />
<label for="probe-source">Probe source</label>
<input id="probe-source" bind:value={working.source} />
<p class="small">Probes {working.source || 'nothing'}</p>
