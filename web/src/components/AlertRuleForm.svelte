<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Adding or editing one alert rule (docs/specs/alerts-switch.md, Behavior 14). -->
<script lang="ts">
  import { onMount } from 'svelte';
  import { app } from '../lib/state.svelte';
  import type { AlertRuleConfig, AlertRuleSpec, Severity } from '../lib/types';

  const SEVERITIES: Severity[] = ['info', 'warning', 'critical'];
  const LABEL: Record<Severity, string> = {
    info: 'Info',
    warning: 'Warning',
    critical: 'Critical',
  };

  let {
    rule,
    error,
    busy,
    onsubmit,
    oncancel,
  }: {
    /** The rule to edit; null adds one. */
    rule: AlertRuleConfig | null;
    /** The API's reason for refusing the last save, shown next to the form. */
    error: string | null;
    busy: boolean;
    onsubmit: (spec: AlertRuleSpec) => void;
    oncancel: () => void;
  } = $props();

  // The form's own copy: a refused save keeps what was typed. The parent keys the form on the
  // rule, so a different rule mounts a new form.
  // svelte-ignore state_referenced_locally
  const start = rule;
  let name = $state(start?.name ?? '');
  let location = $state(start?.location ?? '');
  let device = $state(start?.device ?? '');
  let property = $state(start?.property ?? '');
  let direction = $state<'above' | 'below'>(start?.direction ?? 'above');
  let levels = $state(
    Object.fromEntries(
      SEVERITIES.map((s) => [
        s,
        { on: start?.levels[s].on ?? s === 'warning', value: start?.levels[s].value ?? null },
      ]),
    ) as Record<Severity, { on: boolean; value: number | null }>,
  );
  let hysteresis = $state<number | null>(start?.hysteresis ?? 0);
  let hold = $state(start && start.hold !== '0s' ? start.hold : '');
  let repeat = $state(start?.repeat ?? '');

  const devices = $derived(
    Object.values(app.devices).sort((a, b) => a.label.localeCompare(b.label)),
  );
  /** A device the rule names other than by a known id: by friendly name, or one not found. */
  const named = $derived(start?.device && !app.devices[start.device] ? start.device : null);
  const namedDevice = $derived(
    named ? Object.values(app.devices).find((d) => d.friendly_name === named) : undefined,
  );

  let nameInput = $state<HTMLInputElement>();
  onMount(() => nameInput?.focus());
  const properties = $derived(
    [
      ...new Set(
        (device ? devices.filter((d) => d.id === device) : devices).flatMap((d) =>
          d.properties.filter((p) => p.type === 'numeric').map((p) => p.property),
        ),
      ),
    ].sort(),
  );

  const num = (v: number | null | undefined) =>
    v === null || v === undefined || Number.isNaN(v) ? null : v;

  function submit(e: SubmitEvent): void {
    e.preventDefault();
    onsubmit({
      name,
      location: location || null,
      device: device || null,
      property,
      direction,
      levels: Object.fromEntries(
        SEVERITIES.map((s) => [s, { on: levels[s].on, value: num(levels[s].value) }]),
      ) as AlertRuleSpec['levels'],
      hysteresis: num(hysteresis) as number,
      hold: hold.trim() || '0s',
      repeat: repeat.trim() || null,
    });
  }

  const id = (field: string) => `rule-${field}`;
</script>

<form class="rule-form" onsubmit={submit} aria-labelledby={id('heading')}>
  <h3 id={id('heading')}>{rule ? `Edit ${rule.name}` : 'Add rule'}</h3>
  <label for={id('name')}>Name</label>
  <input id={id('name')} bind:this={nameInput} bind:value={name} maxlength="60" required />

  <label for={id('location')}>Location</label>
  <select id={id('location')} bind:value={location}>
    <option value="">Any location</option>
    {#each app.site?.locations ?? [] as l (l.id)}<option value={l.id}>{l.name}</option>{/each}
  </select>

  <label for={id('device')}>Device</label>
  <select id={id('device')} bind:value={device}>
    <option value="">Any device</option>
    {#if named}
      <option value={named}>
        {namedDevice ? `${namedDevice.label} (named ${named})` : `${named} (not found)`}
      </option>
    {/if}
    {#each devices as d (d.id)}<option value={d.id}>{d.label}</option>{/each}
  </select>

  <label for={id('property')}>Property</label>
  <input
    id={id('property')}
    bind:value={property}
    list={id('properties')}
    maxlength="64"
    required
  />
  <datalist id={id('properties')}>
    {#each properties as p (p)}<option value={p}></option>{/each}
  </datalist>

  <label for={id('direction')}>Alert when the value is</label>
  <select id={id('direction')} bind:value={direction}>
    <option value="above">above a level</option>
    <option value="below">below a level</option>
  </select>

  <fieldset>
    <legend>Levels</legend>
    {#each SEVERITIES as s (s)}
      <div class="level">
        <label><input type="checkbox" bind:checked={levels[s].on} /> {LABEL[s]}</label>
        <input
          type="number"
          step="any"
          aria-label="{LABEL[s]} value"
          bind:value={levels[s].value}
        />
      </div>
    {/each}
  </fieldset>

  <label for={id('hysteresis')}>Hysteresis</label>
  <input id={id('hysteresis')} type="number" step="any" min="0" bind:value={hysteresis} />
  <p class="small muted">How far back past a level the value goes before the level ends.</p>

  <label for={id('hold')}>For</label>
  <input id={id('hold')} bind:value={hold} aria-describedby={id('hold-hint')} />
  <p class="small muted" id={id('hold-hint')}>
    How long a breach lasts before it fires, such as 10m. Blank fires at once.
  </p>

  <label for={id('repeat')}>Repeat</label>
  <input id={id('repeat')} bind:value={repeat} aria-describedby={id('repeat-hint')} />
  <p class="small muted" id={id('repeat-hint')}>
    How often a firing alert notifies again, such as 4h. Blank uses the default repeat.
  </p>

  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <div class="row">
    <button type="submit" disabled={busy}>Save rule</button>
    <button type="button" onclick={oncancel}>Cancel</button>
  </div>
</form>

<style>
  .rule-form {
    display: grid;
    gap: 6px;
    max-width: 28rem;
    margin-top: 12px;
  }
  .rule-form p {
    margin: 0;
  }
  .level {
    display: flex;
    gap: 8px;
    align-items: center;
  }
  .level label {
    min-width: 6rem;
  }
</style>
