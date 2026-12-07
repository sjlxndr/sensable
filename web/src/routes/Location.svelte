<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceCard from '../components/DeviceCard.svelte';
  import PanelView from '../components/PanelView.svelte';
  import RuleSummary from '../components/RuleSummary.svelte';
  import TimeRange from '../components/TimeRange.svelte';
  import { get } from '../lib/api';
  import { outputCandidates, type Automation } from '../lib/automations';
  import { label } from '../lib/format';
  import { panelsOf } from '../lib/locationPanels';
  import { app } from '../lib/state.svelte';

  let { id }: { id: string } = $props();

  const loc = $derived(app.site?.locations.find((l) => l.id === id));
  const panels = $derived(panelsOf(app.panels, id));
  const devices = $derived(
    app.deviceList
      .filter((d) => d.location?.id === id)
      .sort((a, b) => a.label.localeCompare(b.label)),
  );
  // Rules acting on this location's devices (docs/specs/automations-by-location.md).
  const switchable = $derived(devices.filter((d) => outputCandidates(d).length));
  let outputs = $state<Record<string, Automation[]>>({});
  // The resync count and event count each device was last read at, so one device's event
  // reads only that device.
  const readAt: Record<string, string> = {};

  $effect(() => {
    const resync = app.resyncs;
    for (const d of switchable) {
      const at = `${resync}:${app.automationChanges[d.id] ?? 0}`;
      if (readAt[d.id] === at) continue;
      readAt[d.id] = at;
      get<Automation[]>(`/devices/${encodeURIComponent(d.id)}/automation`)
        .then((list) => {
          if (readAt[d.id] === at) outputs[d.id] = list;
        })
        .catch(() => {
          if (readAt[d.id] === at) delete outputs[d.id];
        });
    }
  });

  const rows = $derived(
    switchable.flatMap((d) => {
      const props = outputCandidates(d);
      const named = (a: Automation) =>
        label(
          props.find((p) => p.property === a.property),
          a.property,
        );
      return (outputs[d.id] ?? [])
        .map((a) => ({ device: d, output: a, name: props.length > 1 ? named(a) : null }))
        .sort((x, y) => named(x.output).localeCompare(named(y.output)));
    }),
  );
  const editor = $derived(app.has('admin') && app.site?.device_settings_source === 'database');
  const hours = $derived(app.rangeHours);
</script>

{#if !loc}
  <h1>Location not found</h1>
  <p><a href="/">Back to dashboard</a></p>
{:else}
  <p class="small"><a href="/">← Dashboard</a></p>
  <h1>{loc.name}</h1>

  {#if panels.length}
    <TimeRange />
  {/if}

  {#each panels as p (p.id)}
    <PanelView panel={p} {hours} />
  {/each}

  {#if rows.length}
    <section aria-labelledby="rules-heading">
      <h2 id="rules-heading">Automation rules</h2>
      {#each rows as r (`${r.device.id}/${r.output.property}`)}
        <div class="card">
          <h3>
            <a href="/devices/{encodeURIComponent(r.device.id)}">{r.device.label}</a>{#if r.name}: {r.name}{/if}
          </h3>
          <RuleSummary output={r.output} />
        </div>
      {/each}
    </section>
  {/if}

  <section aria-labelledby="devices-heading">
    <h2 id="devices-heading">Devices</h2>
    {#if devices.length}
      <div class="grid">
        {#each devices as d (d.id)}
          <DeviceCard device={d} />
        {/each}
      </div>
    {:else}
      <p class="muted">No devices in this location.</p>
    {/if}
  </section>

  {#if editor}
    <p><a href="/admin?location={encodeURIComponent(loc.id)}">Edit panels</a></p>
  {/if}
{/if}
