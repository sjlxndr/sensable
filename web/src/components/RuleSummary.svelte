<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- One output's status, rules, events, winner, fallback and pause, as sentences, on the device page
     and a location's page (docs/specs/automations-by-location.md, Behaviors 2 and 5, and
     docs/specs/scheduled-events.md, Behaviors 14 to 17). -->
<script lang="ts">
  import {
    eventSentence,
    nextSentence,
    ruleSentence,
    statusSentence,
    type Automation,
    type Display,
  } from '../lib/automations';
  import { app } from '../lib/state.svelte';

  let { output }: { output: Automation } = $props();

  const show = $derived<Display>({
    devices: app.devices,
    temp: app.tempUnit,
    tz: app.site?.timezone,
    clock: app.clock,
    hasLocation: app.site?.has_location,
  });
</script>

<p role="status">{statusSentence(output, show)}</p>
{#if output.next}<p class="small muted">{nextSentence(output.next, show)}</p>{/if}
<ul>
  {#each output.rules as r (r.id)}<li>{ruleSentence(r, show)}</li>{/each}
  {#each output.events as e (e.id)}<li>{eventSentence(e, show)}</li>{/each}
</ul>
{#if output.rules.length}
  <p class="small muted">
    When rules disagree, {output.winner} wins. While a sensor is quiet: {output.fallback}. A switch
    by hand pauses the rules for {Math.round(output.pause_for / 60)} min.
  </p>
{/if}
