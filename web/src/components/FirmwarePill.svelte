<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- A device's firmware status pill (docs/specs/firmware-updates.md, Behavior 22); with `href`, a
     link there. -->
<script lang="ts">
  import { pillText, type FirmwareStatus } from '../lib/firmware';

  let { firmware, href }: { firmware: FirmwareStatus | null | undefined; href?: string } = $props();

  const text = $derived(pillText(firmware ?? null));
</script>

{#if text && href}
  <a class="badge info" {href}>{text}</a>
{:else if text}
  <span class="badge info">{text}</span>
{/if}

<style>
  a {
    text-decoration: none;
  }
</style>
