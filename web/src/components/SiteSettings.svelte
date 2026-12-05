<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The site's default preferences and how the installed app presents itself
     (docs/specs/site-settings.md). -->
<script lang="ts">
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { RANGES } from '../lib/ranges';
  import { app } from '../lib/state.svelte';
  import type { SiteSettings } from '../lib/types';

  type Defaults = SiteSettings['user_defaults'];
  type Branding = SiteSettings['branding'];

  let defaults = $state<Defaults | null>(null);
  let branding = $state<Branding | null>(null);
  let defaultsDirty = $state(false);
  let brandingDirty = $state(false);
  let defaultsError = $state<string | null>(null);
  let brandingError = $state<string | null>(null);
  let loadError = $state<string | null>(null);
  let busy = $state(false);
  let status = $state('');

  $effect(() => {
    void app.site; // reloaded on every `site` event, so another admin's change shows here
    get<SiteSettings>('/site/settings')
      .then((s) => {
        loadError = null;
        if (!defaultsDirty) defaults = s.user_defaults;
        if (!brandingDirty) branding = s.branding;
      })
      .catch((e) => (loadError = refusal(e)));
  });

  async function saveDefaults(): Promise<void> {
    busy = true;
    defaultsError = null;
    status = '';
    try {
      const s = await send<SiteSettings>('PATCH', '/site/settings', {
        user_defaults: $state.snapshot(defaults),
      });
      defaults = s.user_defaults;
      defaultsDirty = false;
      status = 'Defaults saved.';
    } catch (e) {
      defaultsError = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }

  async function saveBranding(): Promise<void> {
    busy = true;
    brandingError = null;
    status = '';
    try {
      const s = await send<SiteSettings>('PATCH', '/site/settings', {
        branding: $state.snapshot(branding),
      });
      branding = s.branding;
      brandingDirty = false;
      status = 'App details saved.';
    } catch (e) {
      brandingError = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }

  const editDefaults = () => (defaultsDirty = true);
  const editBranding = () => (brandingDirty = true);
</script>

<section class="card" aria-labelledby="site-settings-heading">
  <h2 id="site-settings-heading">Site</h2>
  {#if loadError}<p role="alert">{loadError}</p>{/if}
  {#if defaults}
    <fieldset>
      <legend>Defaults for each user's preferences</legend>
      <p class="small muted">A preference a user has saved is theirs; these fill in the rest.</p>
      <label class="row">
        <input type="checkbox" bind:checked={defaults.push.enabled} onchange={editDefaults} />
        Send alerts
      </label>
      <label class="row">
        Minimum severity
        <select bind:value={defaults.push.min_severity} onchange={editDefaults}>
          <option value="info">Info and above</option>
          <option value="warning">Warning and above</option>
          <option value="critical">Critical only</option>
        </select>
      </label>
      <label class="row">
        <input type="checkbox" bind:checked={defaults.push.resolved} onchange={editDefaults} />
        Also notify when an alert clears
      </label>
      <label class="row">
        <input
          type="checkbox"
          bind:checked={defaults.push.sticky_critical}
          onchange={editDefaults}
        />
        Keep critical alerts on screen until dismissed
      </label>
      <label class="row">
        Theme
        <select bind:value={defaults.display.theme} onchange={editDefaults}>
          <option value="system">System</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </label>
      <label class="row">
        Clock
        <select
          value={defaults.display.clock ?? ''}
          onchange={(e) => {
            const v = (e.currentTarget as HTMLSelectElement).value;
            defaults!.display.clock = v === '' ? null : (v as '12h' | '24h');
            editDefaults();
          }}
        >
          <option value="">Browser default</option>
          <option value="12h">12-hour</option>
          <option value="24h">24-hour</option>
        </select>
      </label>
      <label class="row">
        Chart range
        <select
          value={String(defaults.display.range_hours)}
          onchange={(e) => {
            defaults!.display.range_hours = Number((e.currentTarget as HTMLSelectElement).value);
            editDefaults();
          }}
        >
          {#each RANGES as r (r.h)}<option value={String(r.h)}>{r.label}</option>{/each}
        </select>
      </label>
      {#if defaultsError}<p role="alert">{defaultsError}</p>{/if}
      <button class="primary" disabled={busy} onclick={saveDefaults}>Save defaults</button>
    </fieldset>
  {/if}
  {#if branding}
    <fieldset>
      <legend>Installed app</legend>
      <p class="small muted">
        Anyone who can reach zbui can read these and the site name, signed in or not. An installed
        app shows a change when its platform next reads them.
      </p>
      <label class="row">
        Description
        <input
          type="text"
          maxlength="200"
          bind:value={branding.description}
          oninput={editBranding}
        />
      </label>
      <label class="row">
        Theme color
        <input type="color" bind:value={branding.theme_color} oninput={editBranding} />
      </label>
      {#if brandingError}<p role="alert">{brandingError}</p>{/if}
      <button class="primary" disabled={busy} onclick={saveBranding}>Save app details</button>
    </fieldset>
  {/if}
  {#if status}<p role="status">{status}</p>{/if}
</section>

<style>
  fieldset {
    display: grid;
    gap: 8px;
    justify-items: start;
  }
</style>
