<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Alert rules and settings (docs/specs/alerts-switch.md, Behavior 14). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type {
    AlertRuleConfig,
    AlertRuleSpec,
    AlertsConfig,
    AlertSettings,
    AlertsImport,
    NotFollowed,
    Severity,
  } from '../lib/types';
  import AlertRuleForm from './AlertRuleForm.svelte';
  import Confirm from './Confirm.svelte';

  const SEVERITIES: Severity[] = ['info', 'warning', 'critical'];
  const onOff = (v: boolean) => (v ? 'on' : 'off');

  const managed = $derived(app.site?.alerts_source === 'database');

  let config = $state<AlertsConfig | null>(null);
  /** The settings form's values; a reload leaves them alone while they hold unsaved edits. */
  let draft = $state<Draft | null>(null);
  let dirty = $state(false);
  let preview = $state<AlertsImport | null>(null);
  let editing = $state<AlertRuleConfig | 'new' | null>(null);
  let deleting = $state<AlertRuleConfig | null>(null);
  let formError = $state<string | null>(null);
  let settingsError = $state<string | null>(null);
  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let switchConfirm = $state<Confirm>();
  let deleteConfirm = $state<Confirm>();
  let heading = $state<HTMLHeadingElement>();
  let rulesHeading = $state<HTMLHeadingElement>();

  /** What `PATCH /alerts/settings` takes: the settings, and `not_followed` beside them. */
  type Draft = AlertSettings & { not_followed: NotFollowed };
  const copy = (c: AlertsConfig): Draft =>
    JSON.parse(JSON.stringify({ ...c.settings, not_followed: c.not_followed }));

  /** Whether the reload succeeded; on failure the list is stale and `error` says why. */
  async function load(): Promise<boolean> {
    try {
      config = await get<AlertsConfig>('/alerts/settings');
      if (!dirty) draft = copy(config);
      return true;
    } catch (e) {
      error = refusal(e);
      return false;
    }
  }

  $effect(() => {
    void app.site; // reloaded on every `site` event, so another admin's change shows here
    if (!managed) return;
    error = null;
    void load();
  });

  function levelsText(r: AlertRuleSpec): string {
    const on = SEVERITIES.filter((s) => r.levels[s].on);
    if (!on.length) return 'no level on';
    return on.map((s) => `${s} ${r.levels[s].value}`).join(', ');
  }

  function matches(r: AlertRuleConfig | AlertRuleSpec): string {
    const loc = r.location
      ? (app.site?.locations.find((l) => l.id === r.location)?.name ?? r.location)
      : null;
    const dev = r.device ? (app.devices[r.device]?.label ?? r.device) : null;
    if (dev && loc) return `${dev}, while in ${loc}`;
    return dev ?? (loc ? `devices in ${loc}` : 'all devices');
  }

  const describe = (r: AlertRuleConfig | AlertRuleSpec) =>
    `${matches(r)}: ${r.property} ${r.direction} (${levelsText(r)})`;

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<AlertsImport>('/alerts/import');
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
      await send('POST', '/alerts/import');
      await app.reloadSite();
      status = `Alerts are managed in ${app.appName} now.`;
    } catch (e) {
      error = refusal(e);
    } finally {
      busy = false;
    }
    heading?.focus();
  }

  async function saveSettings(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (!draft) return;
    const blank = (v: string | null) => (v && v.trim()) || null;
    const body: Draft = {
      ...draft,
      stale: { ...draft.stale, after: blank(draft.stale.after) },
      battery_low: { ...draft.battery_low, repeat: blank(draft.battery_low.repeat) },
      repeat: blank(draft.repeat),
    };
    busy = true;
    settingsError = null;
    status = '';
    try {
      config = await send<AlertsConfig>('PATCH', '/alerts/settings', body);
      dirty = false;
      draft = copy(config);
      status = 'Alert settings saved.';
    } catch (err) {
      settingsError = `Not saved: ${refusal(err)}`;
    } finally {
      busy = false;
    }
  }

  function edit(r: AlertRuleConfig | 'new'): void {
    formError = null;
    editing = r;
  }

  /** Once the form has gone, focus what opened it: Add rule, or the rule's Edit button. */
  async function focusAfterForm(was: AlertRuleConfig | 'new'): Promise<void> {
    await tick();
    const id = was === 'new' ? 'alert-rule-add' : `alert-rule-edit-${was.id}`;
    (document.getElementById(id) ?? rulesHeading)?.focus();
  }

  function cancelForm(): void {
    const was = editing;
    editing = null;
    if (was) void focusAfterForm(was);
  }

  async function saveRule(spec: AlertRuleSpec): Promise<void> {
    const was = editing;
    if (!was) return;
    busy = true;
    formError = null;
    status = '';
    let saved = false;
    try {
      if (was === 'new') await send('POST', '/alert-rules', spec);
      else await send('PUT', `/alert-rules/${encodeURIComponent(was.id)}`, spec);
      editing = null;
      saved = true;
      if (await load()) status = `Rule ${spec.name} saved.`;
    } catch (e) {
      formError = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
    if (saved) await focusAfterForm(was);
  }

  async function askDelete(r: AlertRuleConfig): Promise<void> {
    deleting = r;
    await tick();
    deleteConfirm?.open();
  }

  async function doDelete(): Promise<void> {
    const r = deleting;
    if (!r) return;
    busy = true;
    error = null;
    status = '';
    try {
      await send('DELETE', `/alert-rules/${encodeURIComponent(r.id)}`);
      if (editing !== 'new' && editing?.id === r.id) editing = null;
      if (await load()) status = `Rule ${r.name} deleted.`;
    } catch (e) {
      error = `Not deleted: ${refusal(e)}`;
    } finally {
      busy = false;
      deleting = null;
    }
    await tick();
    // Confirm leaves focus alone after its action, and a deleted rule's button is gone.
    rulesHeading?.focus();
  }
</script>

{#snippet severity(id: string, label: string, value: Severity, set: (v: Severity) => void)}
  <label for={id}>{label}</label>
  <select
    {id}
    {value}
    onchange={(e) => {
      set(e.currentTarget.value as Severity);
      dirty = true;
    }}
  >
    {#each SEVERITIES as s (s)}<option value={s}>{s}</option>{/each}
  </select>
{/snippet}

<section class="card" aria-labelledby="alerts-heading">
  <h2 id="alerts-heading" tabindex="-1" bind:this={heading}>Alerts</h2>
  {#if managed && config && draft}
    <form class="settings" onsubmit={saveSettings} oninput={() => (dirty = true)}>
      <fieldset>
        <legend>Device offline</legend>
        <label><input type="checkbox" bind:checked={draft.offline.on} /> On</label>
        {@render severity('offline-severity', 'Severity', draft.offline.severity, (v) => {
          draft!.offline.severity = v;
        })}
      </fieldset>
      <fieldset>
        <legend>No recent data</legend>
        <label><input type="checkbox" bind:checked={draft.stale.on} /> On</label>
        {@render severity('stale-severity', 'Severity', draft.stale.severity, (v) => {
          draft!.stale.severity = v;
        })}
        <label for="stale-after-default">Default stale-after</label>
        <input
          id="stale-after-default"
          bind:value={draft.stale.after}
          aria-describedby="stale-after-default-hint"
        />
        <p class="small muted" id="stale-after-default-hint">
          Such as 2h. Blank: only devices with their own stale-after raise it.
        </p>
      </fieldset>
      <fieldset>
        <legend>Battery low</legend>
        <label><input type="checkbox" bind:checked={draft.battery_low.on} /> On</label>
        {@render severity('battery-severity', 'Severity', draft.battery_low.severity, (v) => {
          draft!.battery_low.severity = v;
        })}
        <label for="battery-percent">Below percent</label>
        <input
          id="battery-percent"
          type="number"
          step="any"
          min="1"
          max="99"
          bind:value={draft.battery_low.percent}
        />
        <label for="battery-hysteresis">Hysteresis</label>
        <input
          id="battery-hysteresis"
          type="number"
          step="any"
          min="0"
          bind:value={draft.battery_low.hysteresis}
        />
        <label for="battery-repeat">Repeat</label>
        <input
          id="battery-repeat"
          bind:value={draft.battery_low.repeat}
          aria-describedby="battery-repeat-hint"
        />
        <p class="small muted" id="battery-repeat-hint">Blank uses the default repeat.</p>
      </fieldset>
      <fieldset>
        <legend>Firmware update available</legend>
        <label><input type="checkbox" bind:checked={draft.firmware_update.on} /> On</label>
        {@render severity('firmware-severity', 'Severity', draft.firmware_update.severity, (v) => {
          draft!.firmware_update.severity = v;
        })}
        <p class="small muted">Notifies once per update, with no reminders.</p>
      </fieldset>
      <fieldset>
        <legend>Device not following its automation</legend>
        <label><input type="checkbox" bind:checked={draft.not_followed.on} /> On</label>
        {@render severity('not-followed-severity', 'Severity', draft.not_followed.severity, (v) => {
          draft!.not_followed.severity = v;
        })}
        <label for="not-followed-after">After</label>
        <input
          id="not-followed-after"
          required
          bind:value={draft.not_followed.after}
          aria-describedby="not-followed-after-hint"
        />
        <p class="small muted" id="not-followed-after-hint">
          It fires at the first retry after this time.
        </p>
      </fieldset>
      <fieldset>
        <legend>Notifications</legend>
        <label for="alerts-repeat">Default repeat</label>
        <input id="alerts-repeat" bind:value={draft.repeat} aria-describedby="alerts-repeat-hint" />
        <p class="small muted" id="alerts-repeat-hint">
          How often a firing alert notifies again, such as 4h. Blank: no reminders.
        </p>
        <label for="alerts-cap">Push notifications per hour, at most</label>
        <input
          id="alerts-cap"
          type="number"
          min="1"
          max="1000"
          bind:value={draft.max_notifications_per_hour}
        />
      </fieldset>
      {#if settingsError}<div class="banner crit" role="alert">{settingsError}</div>{/if}
      <p><button type="submit" disabled={busy}>Save alert settings</button></p>
    </form>

    <h3 tabindex="-1" bind:this={rulesHeading}>Rules</h3>
    {#if config.rules.length}
      <ul class="rules">
        {#each config.rules as r (r.id)}
          <li class="row spread">
            <div>
              <strong>{r.name}</strong>
              {#if !r.device_found}<span class="badge warn">device not found</span>{/if}
              <div class="small muted">{describe(r)}</div>
            </div>
            <div class="row">
              <button
                id="alert-rule-edit-{r.id}"
                aria-label="Edit {r.name}"
                disabled={busy}
                onclick={() => edit(r)}
              >
                Edit
              </button>
              <button aria-label="Delete {r.name}" disabled={busy} onclick={() => askDelete(r)}>
                Delete
              </button>
            </div>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="muted">No rules.</p>
    {/if}
    {#if editing}
      {#key editing}
        <AlertRuleForm
          rule={editing === 'new' ? null : editing}
          error={formError}
          {busy}
          onsubmit={saveRule}
          oncancel={cancelForm}
        />
      {/key}
    {:else}
      <p>
        <button id="alert-rule-add" disabled={busy} onclick={() => edit('new')}>Add rule</button>
      </p>
    {/if}
  {:else if !managed}
    <p class="small muted">
      Alert rules and the built-in alerts are set in config/sensable.yaml. Manage them in {app.appName}
      instead to change them here.
    </p>
    <p><button disabled={busy} onclick={openSwitch}>Manage alerts in {app.appName}</button></p>
  {/if}

  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={switchConfirm}
    id="alerts-switch"
    title="Manage alerts in {app.appName}"
    action="Switch"
    onconfirm={doSwitch}
  >
    {#if preview}
      {@const s = preview.settings}
      <p>This copies these settings and rules into {app.appName}'s database:</p>
      <ul>
        <li>Device offline: {onOff(s.offline.on)}, {s.offline.severity}</li>
        <li>
          No recent data: {onOff(s.stale.on)}, {s.stale.severity}, default stale-after
          {s.stale.after ?? 'none'}
        </li>
        <li>
          Battery low: {onOff(s.battery_low.on)}, {s.battery_low.severity}, below
          {s.battery_low.percent}%
        </li>
        <li>
          Firmware update available: {onOff(s.firmware_update.on)}, {s.firmware_update.severity}
        </li>
        <li>Default repeat: {s.repeat ?? 'none'}</li>
        <li>Push notifications per hour, at most: {s.max_notifications_per_hour}</li>
        {#each preview.rules as r (r.id)}<li>Rule {r.name}: {describe(r)}</li>{/each}
      </ul>
      {#if preview.unresolved.length}
        <p>
          These rules name a device {app.appName} does not know, and match nothing until edited:
        </p>
        <ul>
          {#each preview.unresolved as id (id)}<li>{id}</li>{/each}
        </ul>
      {/if}
      {#if preview.adjusted.length}
        <p>These values are stored differently:</p>
        <ul>
          {#each preview.adjusted as a, i (i)}
            <li>{a.rule ? `Rule ${a.rule}` : 'Setting'} {a.field}: {JSON.stringify(a.value)}</li>
          {/each}
        </ul>
      {/if}
      {#if preview.dropped.length}
        <p>These rules are not copied, and their active alerts resolve:</p>
        <ul>
          {#each preview.dropped as d (d.rule)}<li>{d.rule}: {d.reason}</li>{/each}
        </ul>
      {/if}
      <p>
        From then on admins change alerts here, and editing config/sensable.yaml no longer does.
      </p>
      <p><strong>This is one-way: there is no switch back to the file.</strong></p>
    {/if}
  </Confirm>

  <Confirm
    bind:this={deleteConfirm}
    id="alert-rule-delete"
    title="Delete rule {deleting?.name ?? ''}?"
    action="Delete"
    onconfirm={doDelete}
    oncancel={() => (deleting = null)}
  >
    <p>Its active alerts resolve, and it leaves every user's muted rules.</p>
  </Confirm>
</section>

<style>
  .settings {
    display: grid;
    gap: 12px;
    max-width: 28rem;
  }
  fieldset {
    display: grid;
    gap: 6px;
  }
  fieldset p {
    margin: 0;
  }
  .rules {
    list-style: none;
    padding: 0;
    margin: 0;
    display: grid;
    gap: 8px;
  }
</style>
