<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Device control, pairing, metrics and firmware updates (docs/specs/features-switch.md,
     docs/specs/firmware-updates.md). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { dateTime } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { Capability, FeatureKey, Features, FeatureValues } from '../lib/types';
  import Confirm from './Confirm.svelte';

  const ITEMS: { key: FeatureKey; label: string; hint: string; risky: boolean }[] = [
    {
      key: 'control',
      label: 'Device control',
      hint: 'Operators can switch writable devices and change their settings.',
      risky: true,
    },
    {
      key: 'pairing',
      label: 'Pairing',
      hint: 'Admins can pair and remove devices.',
      risky: true,
    },
    {
      key: 'metrics',
      label: 'Metrics',
      hint: 'Prometheus metrics at /metrics, with no role check.',
      risky: false,
    },
    {
      key: 'firmware',
      label: 'Firmware updates',
      hint: 'Admins can check for and install firmware updates on devices.',
      risky: false,
    },
  ];
  // The Pairing and Firmware updates switches show only while some enabled transport has the
  // capability of the same name.
  const CAPABILITY: Partial<Record<FeatureKey, Capability>> = {
    pairing: 'pairing',
    firmware: 'firmware',
  };
  const switches = $derived(
    ITEMS.filter((i) => {
      const needs = CAPABILITY[i.key];
      return !needs || app.site?.transports.some((t) => t.capabilities.includes(needs));
    }),
  );
  const label = (key: FeatureKey) => ITEMS.find((i) => i.key === key)!.label;
  const onOff = (v: boolean) => (v ? 'on' : 'off');

  const managed = $derived(app.site?.features_source === 'database');

  let features = $state<Features | null>(null);
  let preview = $state<FeatureValues | null>(null);
  let pending = $state<{ key: FeatureKey; input: HTMLInputElement } | null>(null);
  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let switchConfirm = $state<Confirm>();
  let turnOnConfirm = $state<Confirm>();
  let heading = $state<HTMLHeadingElement>();

  $effect(() => {
    void app.site; // reloaded on every `site` event, so another admin's change shows here
    if (!managed) return;
    error = null;
    get<Features>('/features')
      .then((f) => (features = f))
      .catch((e) => (error = refusal(e)));
  });

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<FeatureValues>('/features/import');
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
      await send('POST', '/features/import');
      await app.reloadSite();
      status = `Device control, pairing, metrics and firmware updates are managed in ${app.appName} now.`;
    } catch (e) {
      error = refusal(e);
    } finally {
      busy = false;
    }
    heading?.focus();
  }

  function changed(key: FeatureKey, input: HTMLInputElement): void {
    const item = ITEMS.find((i) => i.key === key)!;
    if (input.checked && item.risky) {
      pending = { key, input };
      turnOnConfirm?.open();
      return;
    }
    void save(key, input);
  }

  function cancelled(): void {
    if (pending) pending.input.checked = false;
    pending = null;
  }

  async function save(key: FeatureKey, input: HTMLInputElement): Promise<void> {
    const value = input.checked;
    pending = null;
    busy = true;
    error = null;
    status = '';
    try {
      features = await send<Features>('PATCH', '/features', { [key]: value });
      await app.reloadSite();
      status = `${label(key)} is ${onOff(value)}.`;
    } catch (e) {
      input.checked = features![key];
      error = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }
</script>

<section class="card" aria-labelledby="features-heading">
  <h2 id="features-heading" tabindex="-1" bind:this={heading}>Features</h2>
  {#if managed && features}
    <div class="items">
      {#each switches as item (item.key)}
        {@const change = features.changed[item.key]}
        <div class="item">
          <label>
            <input
              type="checkbox"
              checked={features[item.key]}
              disabled={busy}
              aria-describedby="feature-{item.key}-hint"
              onchange={(e) => changed(item.key, e.currentTarget)}
            />
            {item.label}
          </label>
          <p class="small muted" id="feature-{item.key}-hint">
            {item.hint}
            {#if change}
              Turned {onOff(change.value)} by {change.by},
              {dateTime(change.at, app.site?.timezone, app.clock)}.
            {/if}
          </p>
        </div>
      {/each}
    </div>
  {:else if !managed}
    <p class="small muted">
      Device control, pairing and firmware updates come from config/sensable.yaml, and metrics from
      <code>SENSABLE_METRICS_ENABLED</code> in .env. Manage them in {app.appName} instead to turn each
      on and off here.
    </p>
    <p>
      <button disabled={busy} onclick={openSwitch}>Manage features in {app.appName}</button>
    </p>
  {/if}

  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={switchConfirm}
    id="features-switch"
    title="Manage features in {app.appName}"
    action="Switch"
    onconfirm={doSwitch}
  >
    {#if preview}
      <p>This copies these values into {app.appName}'s database:</p>
      <ul>
        {#each ITEMS as item (item.key)}<li>{item.label}: {onOff(preview[item.key])}</li>{/each}
      </ul>
      <p>
        From then on admins turn them on and off here, and editing config/sensable.yaml or .env no
        longer changes them.
      </p>
      <p><strong>This is one-way: there is no switch back to the files.</strong></p>
    {/if}
  </Confirm>

  <Confirm
    bind:this={turnOnConfirm}
    id="feature-on"
    title="Turn on {pending ? label(pending.key).toLowerCase() : ''}?"
    action="Turn on"
    onconfirm={() => pending && save(pending.key, pending.input)}
    oncancel={cancelled}
  >
    {#if pending?.key === 'control'}
      <p>
        Operators will be able to switch writable devices, such as plugs and valves, and change the
        settings stored on devices, from {app.appName}.
      </p>
    {:else if pending?.key === 'pairing'}
      <p>Admins will be able to let new devices join, and remove devices.</p>
    {/if}
  </Confirm>
</section>

<style>
  .items {
    display: grid;
    gap: 12px;
  }
  .item p {
    margin: 2px 0 0 26px;
  }
</style>
