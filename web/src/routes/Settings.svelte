<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import DeviceSettingsSwitch from '../components/DeviceSettingsSwitch.svelte';
  import Locations from '../components/Locations.svelte';
  import Pairing from '../components/Pairing.svelte';
  import UnplacedPanels from '../components/UnplacedPanels.svelte';
  import { ApiError, get, send } from '../lib/api';
  import { dateTime } from '../lib/format';
  import { currentSubscription, pushSupport, subscribe, unsubscribe } from '../lib/push';
  import { app } from '../lib/state.svelte';
  import type { Me, Prefs } from '../lib/types';

  let status = $state<string | null>(null);
  let busy = $state(false);
  let thisDeviceEndpoint = $state<string | null>(null);
  const support = pushSupport();

  const me = $derived(app.me);
  const thisSub = $derived(
    me?.push_subscriptions.find(
      (s) => thisDeviceEndpoint && thisDeviceEndpoint.includes(s.endpoint_host),
    ) ?? null,
  );

  $effect(() => {
    if (support.ok)
      void currentSubscription().then((s) => (thisDeviceEndpoint = s?.endpoint ?? null));
  });

  async function refresh(): Promise<void> {
    app.me = await get<Me>('/me');
  }

  async function save(patch: {
    units?: Prefs['units'];
    push?: Partial<Prefs['push']>;
  }): Promise<void> {
    if (!me) return;
    const prefs: Prefs = {
      ...me.prefs,
      ...patch,
      push: { ...me.prefs.push, ...(patch.push ?? {}) },
    };
    try {
      await send('PUT', '/me/preferences', prefs);
      me.prefs = prefs;
      status = 'Saved.';
    } catch (e) {
      status = e instanceof ApiError ? e.detail : String(e);
    }
  }

  async function enablePush(): Promise<void> {
    if (!me?.vapid_public_key) return;
    busy = true;
    status = null;
    try {
      await subscribe(me.vapid_public_key);
      thisDeviceEndpoint = (await currentSubscription())?.endpoint ?? null;
      await refresh();
      status = 'Notifications enabled on this device.';
    } catch (e) {
      status = `Could not enable notifications: ${(e as Error).message}`;
    } finally {
      busy = false;
    }
  }

  async function disablePush(id: string | null): Promise<void> {
    busy = true;
    try {
      await unsubscribe(id);
      thisDeviceEndpoint = null;
      await refresh();
      status = 'Notifications disabled on this device.';
    } finally {
      busy = false;
    }
  }

  async function test(id: string): Promise<void> {
    try {
      await send('POST', `/me/push-subscriptions/${id}/test`);
      status = 'Test notification sent.';
    } catch (e) {
      status = e instanceof ApiError ? e.detail : String(e);
    }
  }

  async function remove(id: string): Promise<void> {
    await send('DELETE', `/me/push-subscriptions/${id}`);
    await refresh();
  }
</script>

<h1>Settings</h1>
{#if me}
  <section class="card">
    <h2>Account</h2>
    <dl class="kv">
      <dt>Signed in as</dt>
      <dd>{me.email}</dd>
      <dt>Role</dt>
      <dd>{me.roles.join(', ')}</dd>
    </dl>
  </section>

  <section class="card">
    <h2>Display</h2>
    <label class="row">
      Temperature unit
      <select
        value={me.prefs.units ?? ''}
        onchange={(e) =>
          save({ units: ((e.currentTarget as HTMLSelectElement).value || null) as Prefs['units'] })}
      >
        <option value="">Site default ({app.site?.units.temperature})</option>
        <option value="celsius">Celsius (°C)</option>
        <option value="fahrenheit">Fahrenheit (°F)</option>
      </select>
    </label>
  </section>

  <section class="card">
    <h2>Notifications</h2>
    {#if !app.site?.features.push}
      <p class="muted">Push notifications are not configured on this server.</p>
    {:else if !support.ok}
      {#if support.reason === 'ios-not-installed'}
        <p>
          On iPhone and iPad, notifications only work once this site is added to your Home Screen
          (iOS 16.4 or later): tap <strong>Share</strong>, then <strong>Add to Home Screen</strong>,
          open it from there, and come back to this page.
        </p>
      {:else if support.reason === 'denied'}
        <p>
          Notifications are blocked for this site. Allow them in your browser settings, then reload.
        </p>
      {:else}
        <p class="muted">This browser does not support Web Push.</p>
      {/if}
    {:else}
      <p class="row">
        {#if thisSub}
          <span class="badge ok">On for this device</span>
          <button disabled={busy} onclick={() => disablePush(thisSub.id)}>Turn off here</button>
          <button disabled={busy} onclick={() => test(thisSub.id)}>Send test</button>
        {:else}
          <button class="primary" disabled={busy} onclick={enablePush}>
            Enable notifications on this device
          </button>
        {/if}
      </p>
    {/if}

    <fieldset>
      <legend>What to notify</legend>
      <label class="row">
        <input
          type="checkbox"
          checked={me.prefs.push.enabled}
          onchange={(e) =>
            save({ push: { enabled: (e.currentTarget as HTMLInputElement).checked } })}
        />
        Send me alerts
      </label>
      <label class="row">
        Minimum severity
        <select
          value={me.prefs.push.min_severity}
          onchange={(e) =>
            save({
              push: {
                min_severity: (e.currentTarget as HTMLSelectElement)
                  .value as Prefs['push']['min_severity'],
              },
            })}
        >
          <option value="info">Info and above</option>
          <option value="warning">Warning and above</option>
          <option value="critical">Critical only</option>
        </select>
      </label>
      <label class="row">
        <input
          type="checkbox"
          checked={me.prefs.push.resolved}
          onchange={(e) =>
            save({ push: { resolved: (e.currentTarget as HTMLInputElement).checked } })}
        />
        Also tell me when an alert clears
      </label>
    </fieldset>

    {#if me.push_subscriptions.length}
      <h3>Your devices</h3>
      <ul class="subs">
        {#each me.push_subscriptions as s (s.id)}
          <li class="row spread">
            <span class="small">
              {s.user_agent?.slice(0, 60) ?? s.endpoint_host}<br />
              <span class="muted">added {dateTime(s.created_at, app.site?.timezone)}</span>
            </span>
            <span class="row">
              <button onclick={() => test(s.id)}>Test</button>
              <button onclick={() => remove(s.id)}>Remove</button>
            </span>
          </li>
        {/each}
      </ul>
    {/if}
  </section>
  {#if status}<p role="status">{status}</p>{/if}

  {#if app.site?.features.pairing && app.has('admin')}<Pairing />{/if}
  {#if app.has('admin')}<Locations />{/if}
  {#if app.has('admin')}<DeviceSettingsSwitch />{/if}
  {#if app.has('admin')}<UnplacedPanels />{/if}

  <section class="card">
    <h2>About</h2>
    <dl class="kv">
      <dt>zbui</dt>
      <dd>{app.site?.version}</dd>
      <dt>Zigbee2MQTT</dt>
      <dd>{app.site?.bridge.version ?? '—'} ({app.site?.bridge.state ?? 'unknown'})</dd>
      <dt>Coordinator</dt>
      <dd>{app.site?.bridge.coordinator ?? '—'}</dd>
      <dt>Channel</dt>
      <dd>{app.site?.bridge.channel ?? '—'}</dd>
    </dl>
    <p class="small">
      <a href="/api/v1/openapi.json" target="_blank" rel="noopener">API description (OpenAPI)</a>
    </p>
  </section>
{/if}

<style>
  section {
    margin-bottom: 16px;
  }
  fieldset {
    border: 1px solid var(--border);
    border-radius: 10px;
    margin-top: 12px;
    display: grid;
    gap: 8px;
  }
  .subs {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 8px;
  }
</style>
