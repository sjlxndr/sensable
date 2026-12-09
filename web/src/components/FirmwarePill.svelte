<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- A device's firmware status pill (docs/specs/firmware-updates.md, Behavior 22). -->
<script lang="ts">
  import { pillText, type FirmwareStatus } from '../lib/firmware';

  let { firmware }: { firmware: FirmwareStatus | null | undefined } = $props();

  const text = $derived(pillText(firmware ?? null));
</script>

{#if text}<span class="badge info">{text}</span>{/if}
