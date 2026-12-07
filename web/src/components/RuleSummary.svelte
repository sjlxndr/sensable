<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- One output's status, rules, winner, fallback and pause, as sentences, on the device page
     and a location's page (docs/specs/automations-by-location.md, Behaviors 2 and 5). -->
<script lang="ts">
  import { ruleSentence, statusSentence, type Automation, type Display } from '../lib/automations';
  import { app } from '../lib/state.svelte';

  let { output }: { output: Automation } = $props();

  const show = $derived<Display>({
    devices: app.devices,
    temp: app.tempUnit,
    tz: app.site?.timezone,
    clock: app.clock,
  });
</script>

<p role="status">{statusSentence(output, show)}</p>
<ul>
  {#each output.rules as r (r.id)}<li>{ruleSentence(r, show)}</li>{/each}
</ul>
<p class="small muted">
  When rules disagree, {output.winner} wins. While a sensor is quiet: {output.fallback}. A switch by
  hand pauses the rules for {Math.round(output.pause_for / 60)} min.
</p>
