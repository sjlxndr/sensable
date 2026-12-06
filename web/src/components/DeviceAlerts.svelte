<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- A device's own alert settings (docs/specs/alerts-per-device.md, Behavior 10). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type { Device, DeviceAlertRule, DeviceAlerts, Severity } from '../lib/types';

  const SEVERITIES: Severity[] = ['info', 'warning', 'critical'];
  const LABEL: Record<Severity, string> = {
    info: 'Info',
    warning: 'Warning',
    critical: 'Critical',
  };

  interface Draft {
    own: boolean;
    on: boolean;
    severity: Severity | '';
    percent: number | null;
    levels: Record<Severity, { on: boolean; value: number | null }>;
  }

  let { device }: { device: Device } = $props();

  const base = $derived(`/devices/${encodeURIComponent(device.id)}/alerts`);
  // docs/specs/alerts-unplaced-devices.md, Behavior 4.
  const unplaced = $derived(
    app.site?.locations_source === 'database' && device.in_catalog && device.location === null,
  );
  const path = (r: DeviceAlertRule) => `${base}/${encodeURIComponent(r.id)}`;

  let data = $state<DeviceAlerts | null>(null);
  let loadError = $state<string | null>(null);
  let drafts = $state<Record<string, Draft>>({});
  let errors = $state<Record<string, string>>({});
  let offError = $state<string | null>(null);
  let busy = $state(false);
  let status = $state('');
  // A group edited since it was last loaded or saved keeps its fields across a reload.
  const dirty: Record<string, boolean> = {};

  const applying = $derived(data?.rules.filter((r) => r.applies) ?? []);
  const stranded = $derived(data?.rules.filter((r) => !r.applies) ?? []);

  function draftOf(r: DeviceAlertRule): Draft {
    const o = r.override;
    const lv = o?.levels ?? r.site.levels;
    return {
      own: o !== null,
      on: o?.on ?? r.site.on,
      severity: o?.severity ?? '',
      percent: o?.percent ?? r.site.percent,
      levels: Object.fromEntries(
        SEVERITIES.map((s) => [s, { on: lv?.[s].on ?? false, value: lv?.[s].value ?? null }]),
      ) as Draft['levels'],
    };
  }

  function show(got: DeviceAlerts): void {
    for (const r of got.rules) if (!dirty[r.id]) drafts[r.id] = draftOf(r);
    data = got;
  }

  async function load(): Promise<void> {
    try {
      show(await get<DeviceAlerts>(base));
      loadError = null;
    } catch (e) {
      loadError = refusal(e);
    }
  }

  // Reloaded on every `site` event, so another admin's change shows here.
  $effect(() => {
    void app.site;
    void load();
  });

  function siteLine(r: DeviceAlertRule): string {
    const s = r.site;
    if (r.kind === 'threshold') {
      const on = SEVERITIES.filter((x) => s.levels?.[x].on);
      return `Site: ${on.map((x) => `${x} ${r.direction} ${s.levels![x].value}`).join(', ')}`;
    }
    let line = `Site: ${s.on ? 'on' : 'off'}, ${s.severity}`;
    if (r.kind === 'stale' && s.after) line += `, after ${s.after}`;
    if (r.kind === 'battery') line += `, below ${s.percent}%`;
    return line;
  }

  /** The override to store: a value left as the site's is sent as null, so it follows the
   * site's later changes. */
  function body(r: DeviceAlertRule, d: Draft): Record<string, unknown> {
    const site = r.site.levels;
    const same =
      site === null ||
      SEVERITIES.every((s) => d.levels[s].on === site[s].on && d.levels[s].value === site[s].value);
    return {
      on: d.on,
      severity: d.severity || null,
      percent: d.percent === r.site.percent ? null : d.percent,
      levels: same ? null : Object.fromEntries(SEVERITIES.map((s) => [s, { ...d.levels[s] }])),
    };
  }

  /** Runs a write; on success shows the device's settings and announces `done`. Focus then
   * goes to the element with id `back()`, since the control was disabled while it ran. */
  async function run(
    fn: () => Promise<DeviceAlerts | null>,
    done: string,
    fail: (msg: string) => void,
    ok: () => void,
    back: () => string,
  ): Promise<void> {
    busy = true;
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      const got = (await fn()) ?? (await get<DeviceAlerts>(base));
      ok();
      show(got);
      status = done;
    } catch (e) {
      fail(refusal(e));
    } finally {
      busy = false;
    }
    await tick();
    document.getElementById(back())?.focus();
  }

  async function setOff(e: Event): Promise<void> {
    const box = e.currentTarget as HTMLInputElement;
    const off = !box.checked;
    offError = null;
    await run(
      () => send<DeviceAlerts>('PATCH', base, { off }),
      off ? `Alerts are off for ${device.label}.` : `Alerts are on for ${device.label}.`,
      (m) => {
        offError = m;
        box.checked = !(data?.off ?? false);
      },
      () => {},
      () => 'device-alerts-off',
    );
  }

  async function save(r: DeviceAlertRule): Promise<void> {
    const d = drafts[r.id]!;
    delete errors[r.id];
    await run(
      d.own
        ? () => send<DeviceAlerts>('PUT', path(r), body(r, d))
        : async () => {
            await send<void>('DELETE', path(r));
            return null;
          },
      d.own ? `Saved ${r.name}.` : `${r.name} uses the site's setting.`,
      (m) => (errors[r.id] = m),
      () => (dirty[r.id] = false),
      () => {
        // A reload during the save can leave the rule no longer applying, and its group gone.
        const button = document.getElementById(`device-alerts-save-${r.id}`);
        if (!(button instanceof HTMLButtonElement)) return 'device-alerts';
        return button.disabled ? `device-alerts-own-${r.id}` : button.id;
      },
    );
  }

  async function remove(r: DeviceAlertRule): Promise<void> {
    delete errors[r.id];
    const at = stranded.findIndex((x) => x.id === r.id);
    await run(
      async () => {
        await send<void>('DELETE', path(r));
        return null;
      },
      `Removed the setting of ${r.name}.`,
      (m) => (errors[r.id] = m),
      () => (dirty[r.id] = false),
      () => {
        const left = stranded[Math.min(at, stranded.length - 1)];
        return left ? `device-alerts-remove-${left.id}` : 'device-alerts';
      },
    );
  }
</script>

<div class="alerts">
  <h3 id="device-alerts" tabindex="-1">Alerts</h3>
  {#if unplaced}<p>No alerts until it has a location.</p>{/if}
  {#if loadError}<div class="banner crit" role="alert">{loadError}</div>{/if}
  {#if data}
    <p>
      <label class="check">
        <input
          id="device-alerts-off"
          type="checkbox"
          checked={!data.off}
          disabled={busy}
          onchange={setOff}
        />
        Raise alerts for this device
      </label>
    </p>
    {#if offError}<div class="banner crit" role="alert">{offError}</div>{/if}

    {#each applying as r (r.id)}
      {@const d = drafts[r.id]!}
      <fieldset oninput={() => (dirty[r.id] = true)} onchange={() => (dirty[r.id] = true)}>
        <legend>{r.name}</legend>
        <p class="small muted">{siteLine(r)}</p>
        <label class="check">
          <input id="device-alerts-own-{r.id}" type="checkbox" bind:checked={d.own} />
          Own setting for this device
        </label>
        {#if d.own}
          <label class="check"><input type="checkbox" bind:checked={d.on} /> On</label>
          {#if r.kind === 'threshold'}
            {#each SEVERITIES as s (s)}
              <div class="level">
                <label class="check">
                  <input type="checkbox" bind:checked={d.levels[s].on} />
                  {LABEL[s]}
                </label>
                <input
                  type="number"
                  step="any"
                  aria-label="{LABEL[s]} value"
                  bind:value={d.levels[s].value}
                />
              </div>
            {/each}
          {:else}
            <label>
              Severity
              <select bind:value={d.severity}>
                <option value="">Site's</option>
                {#each SEVERITIES as s (s)}<option value={s}>{LABEL[s]}</option>{/each}
              </select>
            </label>
            {#if r.kind === 'battery'}
              <label>
                Percent
                <input type="number" min="1" max="99" step="any" bind:value={d.percent} />
              </label>
            {/if}
          {/if}
        {/if}
        <span class="row">
          <button
            id="device-alerts-save-{r.id}"
            type="button"
            disabled={busy || (!d.own && r.override === null)}
            onclick={() => save(r)}
          >
            Save
          </button>
        </span>
        {#if errors[r.id]}<p class="error small" role="alert">{errors[r.id]}</p>{/if}
      </fieldset>
    {/each}

    {#if stranded.length}
      <h4 id="device-alerts-stranded">Rules that no longer match</h4>
      <ul aria-labelledby="device-alerts-stranded">
        {#each stranded as r (r.id)}
          <li>
            <span>{r.name}</span>
            <button
              id="device-alerts-remove-{r.id}"
              type="button"
              disabled={busy}
              aria-label="Remove {r.name}"
              onclick={() => remove(r)}
            >
              Remove
            </button>
            {#if errors[r.id]}<p class="error small" role="alert">{errors[r.id]}</p>{/if}
          </li>
        {/each}
      </ul>
    {/if}
  {/if}
  <p class="small" role="status">{status}</p>
</div>

<style>
  fieldset {
    display: grid;
    gap: 6px;
    max-width: 28rem;
    margin-bottom: 12px;
  }
  fieldset input[type='number'] {
    max-width: 8rem;
  }
  fieldset p {
    margin: 0;
  }
  .check {
    display: flex;
    gap: 6px;
    align-items: center;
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
