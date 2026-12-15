<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Rules that switch the device's on/off properties from sensor readings
     (docs/specs/automations.md, Behaviors 16 to 18). -->
<script lang="ts">
  import { ApiError, get, send } from '../lib/api';
  import {
    bodyOf,
    draftOf,
    mainReading,
    numericProperties,
    controlNotes,
    outputCandidates,
    sensors,
    DAY_NAMES,
    WEEK,
    type Automation,
    type Display,
    type Draft,
    type RuleDraft,
  } from '../lib/automations';
  import { label } from '../lib/format';
  import RuleSummary from './RuleSummary.svelte';
  import { app } from '../lib/state.svelte';
  import type { Device } from '../lib/types';

  let { device, notes = $bindable({}) }: { device: Device; notes?: Record<string, string> } =
    $props();

  let outputs = $state<Automation[]>([]);
  let drafts = $state<Record<string, Draft>>({});
  let busy = $state<string | null>(null);
  let errors = $state<Record<string, string>>({});

  const uid = $derived(device.id.replace(/[^A-Za-z0-9_-]/g, '_'));
  const candidates = $derived(outputCandidates(device));
  const control = $derived(!!app.site?.features.control);
  const show = $derived<Display>({
    devices: app.devices,
    temp: app.tempUnit,
    tz: app.site?.timezone,
    clock: app.clock,
    hasLocation: app.site?.has_location,
  });
  const hasLocation = $derived(!!app.site?.has_location);
  const sensorList = $derived(sensors(app.devices));

  $effect(() => {
    void app.resyncs;
    const id = device.id;
    void app.automationChanges[id];
    get<Automation[]>(`/devices/${encodeURIComponent(id)}/automation`)
      .then((list) => {
        if (id !== device.id) return;
        outputs = list;
        notes = controlNotes(list);
      })
      .catch(() => {
        outputs = [];
        notes = {};
      });
  });

  function output(prop: string): Automation | undefined {
    return outputs.find((a) => a.property === prop);
  }

  function edit(prop: string): void {
    delete errors[prop];
    drafts[prop] = draftOf(output(prop), show);
  }

  function close(prop: string): void {
    delete errors[prop];
    delete drafts[prop];
  }

  function addEvent(d: Draft): void {
    d.events.push({ set: 'on', at: 'time', time: '', offset: 0, days: [...WEEK] });
  }

  function addRule(d: Draft): void {
    const first = sensorList[0];
    d.rules.push({
      sensor: first?.id ?? '',
      property: mainReading(first),
      op: 'below',
      value: null,
      hold: 0,
      set: 'on',
    });
  }

  function pickSensor(r: RuleDraft, sensor: string): void {
    r.sensor = sensor;
    r.property = mainReading(app.devices[sensor]);
  }

  function path(prop: string): string {
    return `/devices/${encodeURIComponent(device.id)}/automation/${encodeURIComponent(prop)}`;
  }

  async function run(prop: string, call: () => Promise<void>): Promise<void> {
    if (busy) return;
    busy = prop;
    delete errors[prop];
    try {
      await call();
    } catch (e) {
      errors[prop] = e instanceof ApiError ? e.detail : String(e);
    } finally {
      busy = null;
    }
  }

  function save(prop: string, d: Draft, ev: SubmitEvent): Promise<void> {
    ev.preventDefault();
    if (!d.rules.length && !d.events.length) {
      errors[prop] = 'Add a rule or an event to save.';
      return Promise.resolve();
    }
    return run(prop, async () => {
      const a = await send<Automation>('PUT', path(prop), bodyOf(d, show));
      outputs = [...outputs.filter((o) => o.property !== prop), a];
      notes = controlNotes(outputs);
      delete drafts[prop];
    });
  }

  function removeAll(prop: string): Promise<void> {
    return run(prop, async () => {
      if (!confirm(`Remove every rule and event for ${label(propOf(prop), prop)}?`)) return;
      await send('DELETE', path(prop));
      outputs = outputs.filter((o) => o.property !== prop);
      notes = controlNotes(outputs);
      delete drafts[prop];
    });
  }

  function resume(prop: string): Promise<void> {
    return run(prop, async () => {
      await send('POST', `${path(prop)}/resume`);
    });
  }

  function propOf(prop: string) {
    return device.properties.find((p) => p.property === prop);
  }
</script>

{#if candidates.length && (control || outputs.length)}
  <section aria-labelledby="rules-{uid}">
    <h2 id="rules-{uid}">Automation rules</h2>
    {#each candidates as p (p.property)}
      {@const a = output(p.property)}
      {@const d = drafts[p.property]}
      {@const id = `rules-${uid}-${p.property}`}
      <div class="card">
        {#if candidates.length > 1}<h3>{label(p, p.property)}</h3>{/if}
        {#if a}
          <RuleSummary output={a} />
          {#if a.paused_until && app.has('operator')}
            <button aria-disabled={busy === p.property} onclick={() => resume(p.property)}>
              Resume
            </button>
          {/if}
        {:else}
          <p class="muted">No rules.</p>
        {/if}
        {#if app.has('admin')}
          {#if d}
            <form class="grid-form" onsubmit={(ev) => save(p.property, d, ev)}>
              <label for="{id}-winner">When rules disagree</label>
              <select id="{id}-winner" bind:value={d.winner}>
                <option value="on">On wins</option>
                <option value="off">Off wins</option>
              </select>
              <label for="{id}-fallback">While a sensor is quiet</label>
              <select id="{id}-fallback" bind:value={d.fallback}>
                <option value="on">On</option>
                <option value="off">Off</option>
              </select>
              <label for="{id}-pause">Pause after a switch by hand (minutes)</label>
              <input id="{id}-pause" type="number" min="1" max="1440" bind:value={d.pause_for} />
              {#each d.rules as r, i (i)}
                {@const rid = `${id}-${i}`}
                {@const sp = app.devices[r.sensor]?.properties.find(
                  (q) => q.property === r.property,
                )}
                <fieldset>
                  <legend>Rule {i + 1}</legend>
                  <label for="{rid}-set">Turn</label>
                  <select id="{rid}-set" bind:value={r.set}>
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                  <label for="{rid}-sensor">When</label>
                  <select
                    id="{rid}-sensor"
                    value={r.sensor}
                    onchange={(ev) => pickSensor(r, (ev.target as HTMLSelectElement).value)}
                  >
                    {#each sensorList as s (s.id)}<option value={s.id}>{s.label}</option>{/each}
                  </select>
                  <label for="{rid}-property">Reading</label>
                  <select id="{rid}-property" bind:value={r.property}>
                    {#each numericProperties(app.devices[r.sensor]) as q (q.property)}
                      <option value={q.property}>{label(q, q.property)}</option>
                    {/each}
                  </select>
                  <label for="{rid}-op">Is</label>
                  <select id="{rid}-op" bind:value={r.op}>
                    <option value="below">Below</option>
                    <option value="above">Above</option>
                  </select>
                  <label for="{rid}-value">
                    Value{sp?.unit
                      ? ` (${sp.unit === '°C' && app.tempUnit === 'fahrenheit' ? '°F' : sp.unit})`
                      : ''}
                  </label>
                  <input id="{rid}-value" type="number" step="any" required bind:value={r.value} />
                  <label for="{rid}-hold">For at least (minutes)</label>
                  <input id="{rid}-hold" type="number" min="0" max="1440" bind:value={r.hold} />
                  <button type="button" onclick={() => d.rules.splice(i, 1)}>Remove rule</button>
                </fieldset>
              {/each}
              {#each d.events as e, i (i)}
                {@const eid = `${id}-event-${i}`}
                <fieldset>
                  <legend>Event {i + 1}</legend>
                  <label for="{eid}-set">Turn</label>
                  <select id="{eid}-set" bind:value={e.set}>
                    <option value="on">On</option>
                    <option value="off">Off</option>
                  </select>
                  <label for="{eid}-at">At</label>
                  <select
                    id="{eid}-at"
                    bind:value={e.at}
                    aria-describedby={hasLocation ? undefined : `${eid}-sun-note`}
                  >
                    <option value="time">A time</option>
                    <option value="sunrise" disabled={!hasLocation && e.at !== 'sunrise'}>
                      Sunrise
                    </option>
                    <option value="sunset" disabled={!hasLocation && e.at !== 'sunset'}>
                      Sunset
                    </option>
                  </select>
                  {#if !hasLocation}
                    <p id="{eid}-sun-note" class="small muted note">
                      Sunrise and Sunset need the site's location, which is set in Site settings.
                    </p>
                  {/if}
                  {#if e.at === 'time'}
                    <label for="{eid}-time">Time</label>
                    <input id="{eid}-time" type="time" required bind:value={e.time} />
                  {:else}
                    <label for="{eid}-offset">Offset (minutes, before is negative)</label>
                    <input
                      id="{eid}-offset"
                      type="number"
                      min="-180"
                      max="180"
                      step="1"
                      required
                      bind:value={e.offset}
                    />
                  {/if}
                  <fieldset class="days">
                    <legend>Days</legend>
                    {#each WEEK as w (w)}
                      <label class="day">
                        <input type="checkbox" value={w} bind:group={e.days} />
                        {DAY_NAMES[w]}
                      </label>
                    {/each}
                  </fieldset>
                  <button type="button" onclick={() => d.events.splice(i, 1)}>Remove event</button>
                </fieldset>
              {/each}
              <div class="row">
                <button
                  type="button"
                  onclick={() => {
                    delete errors[p.property];
                    addRule(d);
                  }}
                >
                  Add a rule
                </button>
                <button
                  type="button"
                  onclick={() => {
                    delete errors[p.property];
                    addEvent(d);
                  }}
                >
                  Add an event
                </button>
                <button type="submit" class="primary" aria-disabled={busy === p.property}>
                  Save
                </button>
                <button type="button" onclick={() => close(p.property)}>Cancel</button>
              </div>
            </form>
          {:else}
            <div class="row">
              <button onclick={() => edit(p.property)}>{a ? 'Edit rules' : 'Add rules'}</button>
              {#if a}
                <button aria-disabled={busy === p.property} onclick={() => removeAll(p.property)}>
                  Remove all
                </button>
              {/if}
            </div>
          {/if}
        {/if}
        {#if errors[p.property]}
          <p class="error small" role="alert">{errors[p.property]}</p>
        {/if}
      </div>
    {/each}
  </section>
{/if}

<style>
  .card + .card {
    margin-top: 12px;
  }
  .grid-form,
  fieldset {
    display: grid;
    grid-template-columns: max-content minmax(0, 18rem);
    gap: 12px 16px;
    align-items: center;
  }
  .grid-form {
    margin-top: 16px;
  }
  .grid-form select,
  .grid-form input {
    min-width: 0;
    max-width: 100%;
  }
  fieldset {
    grid-column: 1 / -1;
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 12px 16px 16px;
    margin: 4px 0;
  }
  legend {
    font-weight: 600;
    padding: 0 6px;
  }
  .note {
    grid-column: 1 / -1;
    margin: 0;
  }
  fieldset.days {
    display: flex;
    flex-wrap: wrap;
    gap: 4px 14px;
    border: 0;
    padding: 0;
    margin: 0;
  }
  .days legend {
    font-weight: inherit;
    padding: 0;
    margin-bottom: 4px;
  }
  .day {
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }
  fieldset > button,
  .grid-form > .row {
    grid-column: 1 / -1;
    justify-self: start;
  }
  @media (max-width: 36rem) {
    .grid-form,
    fieldset {
      grid-template-columns: minmax(0, 1fr);
      gap: 4px;
    }
    label:not(:first-of-type) {
      margin-top: 10px;
    }
    fieldset > button,
    .grid-form > .row {
      margin-top: 12px;
    }
  }
</style>
