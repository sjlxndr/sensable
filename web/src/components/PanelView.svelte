<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { isShown } from '../lib/locationPanels';
  import type { Panel } from '../lib/types';
  import { PANEL_KINDS } from '../panels/registry';

  /** One panel as a page draws it: its kind's view, or a note saying why it cannot be drawn. */
  let { panel, hours, level = 2 }: { panel: Panel; hours: number; level?: 2 | 3 } = $props();
</script>

<div id="panel-{panel.id}" class="panel">
  {#if !panel.installed}
    <section aria-labelledby="unavailable-{panel.id}">
      <svelte:element this={`h${level}`} id="unavailable-{panel.id}">{panel.title}</svelte:element>
      <p class="muted">This panel's kind, <code>{panel.kind}</code>, is not installed.</p>
    </section>
  {:else if isShown(panel)}
    {@const Kind = PANEL_KINDS[panel.kind]!.Full}
    <Kind {panel} {hours} {level} />
  {:else}
    <section aria-labelledby="unavailable-{panel.id}">
      <svelte:element this={`h${level}`} id="unavailable-{panel.id}">{panel.title}</svelte:element>
      <p class="muted">None of this panel's devices are available.</p>
    </section>
  {/if}
</div>

<style>
  .panel {
    margin-bottom: var(--gap);
  }
</style>
