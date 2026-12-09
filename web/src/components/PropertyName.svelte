<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  // A property's name where it heads its value, marked when Sensable calculates the value
  // (docs/specs/derived-humidity.md, Calculated marker).
  let { name, calculated }: { name: string; calculated: boolean } = $props();
</script>

{#if calculated}
  {name} <span class="calculated">(calculated)</span>
{:else}
  {name}
{/if}

<style>
  .calculated {
    font-weight: 400;
  }
</style>
