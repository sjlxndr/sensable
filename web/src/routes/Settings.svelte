<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { ApiError, get, send } from '../lib/api';
  import { dateTime } from '../lib/format';
  import { savePrefs } from '../lib/prefs';
  import { currentSubscription, pushSupport, subscribe, unsubscribe } from '../lib/push';
  import { app } from '../lib/state.svelte';
  import type { AlertRule, Location, Me, Prefs, PrefsPatch } from '../lib/types';

  let status = $state<string | null>(null);
  let busy = $state(false);
  let thisBrowserEndpoint = $state<string | null>(null);
  const support = pushSupport();

  const me = $derived(app.me);
  const thisSub = $derived(
    me?.push_subscriptions.find(
      (s) => thisBrowserEndpoint && thisBrowserEndpoint.includes(s.endpoint_host),
    ) ?? null,
  );

  $effect(() => {
    if (support.ok)
      void currentSubscription().then((s) => (thisBrowserEndpoint = s?.endpoint ?? null));
  });

  async function refresh(): Promise<void> {
    app.me = await get<Me>('/me');
  }

  let rules = $state<AlertRule[]>([]);
  $effect(() => {
    get<AlertRule[]>('/alert-rules').then(
      (r) => (rules = r),
      (e) => (status = e instanceof ApiError ? e.detail : String(e)),
    );
  });
  const locations = $derived(app.site?.locations ?? []);
  const transports = $derived(app.site?.transports ?? []);
  const childrenOf = (parent: string | null): Location[] =>
    locations.filter((l) => l.parent === parent);

  async function save(patch: PrefsPatch): Promise<void> {
    try {
      await savePrefs(patch);
      status = 'Saved.';
    } catch (e) {
      status = `Not saved: ${e instanceof ApiError ? e.detail : String(e)}`;
    }
  }

  /** Adds `id` to, or takes it out of, one of the mute lists; other ids in it stay. */
  function mute(list: 'muted_rules' | 'muted_locations', id: string, on: boolean): void {
    if (!me) return;
    const rest = me.prefs.push[list].filter((x) => x !== id);
    void save({ push: { [list]: on ? [...rest, id] : rest } });
  }

  async function enablePush(): Promise<void> {
    if (!me?.vapid_public_key) return;
    busy = true;
    status = null;
    try {
      await subscribe(me.vapid_public_key);
      thisBrowserEndpoint = (await currentSubscription())?.endpoint ?? null;
      await refresh();
      status = 'Notifications are on in this browser.';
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
      thisBrowserEndpoint = null;
      await refresh();
      status = 'Notifications are off in this browser.';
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
    <label class="row">
      Clock
      <select
        value={me.prefs.display.clock ?? ''}
        onchange={(e) =>
          save({
            display: {
              clock: ((e.currentTarget as HTMLSelectElement).value ||
                null) as Prefs['display']['clock'],
            },
          })}
      >
        <option value="">Browser default</option>
        <option value="12h">12-hour</option>
        <option value="24h">24-hour</option>
      </select>
    </label>
    <label class="row">
      Theme
      <select
        value={me.prefs.display.theme}
        onchange={(e) =>
          save({
            display: {
              theme: (e.currentTarget as HTMLSelectElement).value as Prefs['display']['theme'],
            },
          })}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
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
          <span class="badge ok">On in this browser</span>
          <button disabled={busy} onclick={() => disablePush(thisSub.id)}>Turn off here</button>
          <button disabled={busy} onclick={() => test(thisSub.id)}>Send test</button>
        {:else}
          <button class="primary" disabled={busy} onclick={enablePush}>
            Turn on notifications in this browser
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
      <label class="row">
        <input
          type="checkbox"
          checked={me.prefs.push.sticky_critical}
          onchange={(e) =>
            save({ push: { sticky_critical: (e.currentTarget as HTMLInputElement).checked } })}
        />
        Keep critical alerts on screen until I dismiss them
      </label>
    </fieldset>

    <fieldset>
      <legend>Mute</legend>
      <p class="small muted">No notifications for these. A location includes the ones inside it.</p>
      {#if rules.length}
        <fieldset>
          <legend>Alert rules</legend>
          <ul class="mutes">
            {#each rules as r (r.id)}
              <li>
                <label class="row">
                  <input
                    type="checkbox"
                    checked={me.prefs.push.muted_rules.includes(r.id)}
                    onchange={(e) =>
                      mute('muted_rules', r.id, (e.currentTarget as HTMLInputElement).checked)}
                  />
                  {r.name} ({r.severity})
                </label>
              </li>
            {/each}
          </ul>
        </fieldset>
      {/if}
      {#if locations.length}
        <fieldset>
          <legend>Locations</legend>
          {@render tree(null)}
        </fieldset>
      {/if}
    </fieldset>

    {#if me.push_subscriptions.length}
      <h3>Where you get notifications</h3>
      <ul class="subs">
        {#each me.push_subscriptions as s (s.id)}
          <li class="row spread">
            <span class="small">
              {s.user_agent?.slice(0, 60) ?? s.endpoint_host}<br />
              <span class="muted">
                added {dateTime(s.created_at, app.site?.timezone, app.clock)}
              </span>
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

  <section class="card about">
    <h2>About</h2>
    <dl class="kv">
      <dt>{app.appName}</dt>
      <dd>{app.site?.version}</dd>
    </dl>
    <h3>Transports</h3>
    {#if transports.length}
      <ul class="transports">
        {#each transports as t (t.kind)}
          <li>
            <h4>
              {t.title}
              {#if t.experimental}<span class="badge warn">Experimental</span>{/if}
            </h4>
            <dl class="kv">
              <dt>Connection</dt>
              <dd>{t.connected ? 'Connected' : 'Disconnected'}</dd>
              {#if t.upstream}
                <dt>Status</dt>
                <dd>{t.upstream === 'online' ? 'Online' : 'Offline'}</dd>
              {/if}
              {#each t.facts as f (f.label)}
                <dt>{f.label}</dt>
                <dd>{String(f.value)}</dd>
              {/each}
            </dl>
          </li>
        {/each}
      </ul>
    {:else}
      <p class="small muted">No transport is enabled.</p>
    {/if}
    <p class="small api-link">
      <a href="/api/v1/openapi.json" target="_blank" rel="noopener">API description (OpenAPI)</a>
    </p>
  </section>
{/if}

{#snippet tree(parent: string | null)}
  <ul class="mutes">
    {#each childrenOf(parent) as l (l.id)}
      <li>
        <label class="row">
          <input
            type="checkbox"
            checked={me!.prefs.push.muted_locations.includes(l.id)}
            onchange={(e) =>
              mute('muted_locations', l.id, (e.currentTarget as HTMLInputElement).checked)}
          />
          {l.name}
        </label>
        {#if childrenOf(l.id).length}{@render tree(l.id)}{/if}
      </li>
    {/each}
  </ul>
{/snippet}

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
  .mutes {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 6px;
  }
  .mutes .mutes {
    padding-left: 24px;
    margin-top: 6px;
  }
  .subs {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 8px;
  }
  .about h3 {
    margin: 20px 0 10px;
  }
  .about :global(dl.kv) {
    grid-template-columns: minmax(8rem, max-content) minmax(0, 1fr);
  }
  .transports {
    list-style: none;
    padding: 0;
    margin: 0;
    display: grid;
    gap: 16px;
  }
  .transports h4 {
    font-size: 0.9rem;
    font-weight: 600;
    margin: 0 0 6px;
  }
  .api-link {
    margin: 20px 0 0;
  }
</style>
