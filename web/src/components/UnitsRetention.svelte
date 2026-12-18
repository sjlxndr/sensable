<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The site's temperature unit and how long stored data is kept
     (docs/specs/units-retention.md). -->
<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { DAY, periodLabel, seconds, wholeDays } from '../lib/retention';
  import { app } from '../lib/state.svelte';
  import type { SiteSettings } from '../lib/types';
  import Confirm from './Confirm.svelte';

  type Unit = SiteSettings['units']['temperature'];
  type Retention = SiteSettings['retention'];
  type Period = keyof Retention;
  type Values = Pick<SiteSettings, 'units' | 'retention'>;
  type Body = { units?: { temperature: Unit }; retention?: Partial<Retention> };
  type Impact = Record<Period, number>;

  const PERIODS: Period[] = ['raw_messages', 'readings'];
  const PERIOD_NAMES: Record<Period, string> = {
    raw_messages: 'Raw messages',
    readings: 'Readings',
  };
  const UNIT_NAMES: Record<Unit, string> = { celsius: 'Celsius', fahrenheit: 'Fahrenheit' };

  let { settings, reload }: { settings: SiteSettings; reload: () => void } = $props();

  let unit = $state<Unit>('celsius');
  // The periods in force: from the last reload, or from this group's own save before the reload
  // that follows it arrives.
  let inForce = $state<Retention>({ raw_messages: '0s', readings: '0s' });
  let days = $state<Record<Period, number | null>>({ raw_messages: null, readings: null });
  let edited = $state({ unit: false, raw_messages: false, readings: false });
  let error = $state<string | null>(null);
  let status = $state('');
  let busy = $state(false);
  let preview = $state<Values | null>(null);
  let impact = $state<Impact | null>(null);
  let pending = $state<Body>({});
  let readingsShorten = $state(false);
  let switchConfirm = $state<Confirm>();
  let deleteConfirm = $state<Confirm>();

  // A reload takes every field the admin has not edited.
  $effect(() => {
    const s = settings;
    untrack(() => {
      inForce = s.retention;
      if (!edited.unit) unit = s.units.temperature;
      for (const k of PERIODS) if (!edited[k]) days[k] = wholeDays(s.retention[k]);
    });
  });

  const fmt = (n: number) => n.toLocaleString();

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<Values>('/site/units-retention/import');
      await tick();
      switchConfirm?.open();
    } catch (e) {
      error = refusal(e);
    }
  }

  async function doSwitch(): Promise<void> {
    busy = true;
    error = null;
    status = '';
    try {
      await send('POST', '/site/units-retention/import');
      await app.reloadSite();
      reload();
      status = `The temperature unit and retention are managed in ${app.appName} now.`;
    } catch (e) {
      error = refusal(e);
    } finally {
      busy = false;
    }
  }

  /** The fields the admin edited, those periods shorter than the ones in force, and an edited
   * period left empty. */
  function changes(): { body: Body; shorter: Period[]; empty: Period | undefined } {
    const body: Body = {};
    if (edited.unit) body.units = { temperature: unit };
    const retention: Partial<Retention> = {};
    const shorter: Period[] = [];
    let empty: Period | undefined;
    for (const k of PERIODS) {
      const n = days[k];
      if (!edited[k]) continue;
      if (n === null) {
        empty ??= k;
        continue;
      }
      retention[k] = `${n}d`;
      if (n * DAY < seconds(inForce[k])) shorter.push(k);
    }
    if (Object.keys(retention).length) body.retention = retention;
    return { body, shorter, empty };
  }

  async function save(): Promise<void> {
    error = null;
    status = '';
    const { body, shorter, empty } = changes();
    if (empty) {
      error = `Not saved: enter a number of days for ${PERIOD_NAMES[empty]}.`;
      return;
    }
    if (!shorter.length) return commit(body);
    busy = true;
    try {
      const query = new URLSearchParams(body.retention as Record<string, string>);
      impact = await get<Impact>(`/site/units-retention/impact?${query}`);
      pending = body;
      readingsShorten = shorter.includes('readings');
      await tick();
      deleteConfirm?.open();
    } catch (e) {
      error = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }

  async function commit(body: Body): Promise<void> {
    busy = true;
    error = null;
    status = '';
    try {
      const s = await send<SiteSettings>('PATCH', '/site/settings', body);
      edited = { unit: false, raw_messages: false, readings: false };
      unit = s.units.temperature;
      inForce = s.retention;
      for (const k of PERIODS) days[k] = wholeDays(s.retention[k]);
      status = 'Units and retention saved.';
    } catch (e) {
      error = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }
</script>

<fieldset>
  <legend>Units and retention</legend>
  {#if settings.units_retention_source === 'database'}
    <label class="row">
      Temperature
      <select bind:value={unit} onchange={() => (edited.unit = true)} aria-describedby="units-help">
        <option value="celsius">Celsius</option>
        <option value="fahrenheit">Fahrenheit</option>
      </select>
    </label>
    <p id="units-help" class="small muted">Users who chose their own unit keep it.</p>
    <label class="row">
      Raw messages (days)
      <input
        type="number"
        min="1"
        max="3650"
        step="1"
        bind:value={days.raw_messages}
        oninput={() => (edited.raw_messages = true)}
      />
    </label>
    <label class="row">
      Readings (days)
      <input
        type="number"
        min="2"
        max="3650"
        step="1"
        bind:value={days.readings}
        oninput={() => (edited.readings = true)}
        aria-describedby="readings-help"
      />
    </label>
    <p id="readings-help" class="small muted">Hourly averages are kept forever.</p>
    {#if error}<p role="alert">{error}</p>{/if}
    <button class="primary" disabled={busy} onclick={save}>Save units and retention</button>
  {:else}
    <p>
      Temperatures in {UNIT_NAMES[settings.units.temperature]}; raw messages kept
      {periodLabel(settings.retention.raw_messages)} and readings
      {periodLabel(settings.retention.readings)}, from config/sensable.yaml.
    </p>
    {#if error}<p role="alert">{error}</p>{/if}
    <button disabled={busy} onclick={openSwitch}>
      Manage units and retention in {app.appName}
    </button>
  {/if}
  <p role="status">{status}</p>
</fieldset>

<Confirm
  bind:this={switchConfirm}
  id="units-retention-switch"
  title="Manage units and retention in {app.appName}"
  action="Switch"
  onconfirm={doSwitch}
>
  {#if preview}
    <p>This copies these values into {app.appName}'s database:</p>
    <ul>
      <li>Temperature: {UNIT_NAMES[preview.units.temperature]}</li>
      <li>Raw messages: {periodLabel(preview.retention.raw_messages)}</li>
      <li>Readings: {periodLabel(preview.retention.readings)}</li>
    </ul>
    <p>From then on admins change them here, and editing config/sensable.yaml no longer does.</p>
    <p><strong>This is one-way: there is no switch back to the file.</strong></p>
  {/if}
</Confirm>

<Confirm
  bind:this={deleteConfirm}
  id="retention-delete"
  title="Delete stored data?"
  action="Delete and save"
  onconfirm={() => commit(pending)}
>
  {#if impact}
    {#if readingsShorten}
      <p>
        This deletes about {fmt(impact.raw_messages)} raw messages and {fmt(impact.readings)}
        readings within 10 minutes. Readings older than {days.readings} days are gone: charts further
        back show hourly averages, and appliance cycles before then show nothing. It cannot be undone.
      </p>
    {:else}
      <p>
        This deletes about {fmt(impact.raw_messages)} raw messages within 10 minutes. It cannot be undone.
      </p>
    {/if}
  {/if}
</Confirm>

<style>
  fieldset {
    display: grid;
    grid-template-columns: minmax(0, 1fr);
    gap: 8px;
    justify-items: start;
  }
  /* A label holding a select fills the column, so long options shrink the select to fit it. */
  fieldset > label:has(select) {
    justify-self: stretch;
  }
  /* The status line stays in the page for screen readers; empty, it adds only the grid's gap. */
  fieldset > p[role='status']:empty {
    margin: 0;
  }
</style>
