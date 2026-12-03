<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { RANGES } from '../lib/ranges';

  /** The picked range in hours, one of `RANGES`. */
  let { hours = $bindable() }: { hours: number } = $props();
</script>

<div class="row" role="group" aria-label="Time range">
  {#each RANGES as r (r.h)}
    <button
      aria-pressed={hours === r.h}
      class:primary={hours === r.h}
      onclick={() => (hours = r.h)}
    >
      {r.label}
    </button>
  {/each}
</div>
