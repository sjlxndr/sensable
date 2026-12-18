<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The site's name, time zone and location (docs/specs/site-area.md), its unit and retention
     (docs/specs/units-retention.md), its default preferences and how the installed app presents
     itself (docs/specs/site-settings.md). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { get, send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { RANGES } from '../lib/ranges';
  import { app } from '../lib/state.svelte';
  import type { SiteSettings } from '../lib/types';
  import AppIcons from './AppIcons.svelte';
  import Confirm from './Confirm.svelte';
  import UnitsRetention from './UnitsRetention.svelte';

  type Defaults = SiteSettings['user_defaults'];
  type Branding = SiteSettings['branding'];
  type Naming = SiteSettings['site'];

  // Browsers leave UTC out of their list.
  const BROWSER_ZONES = Intl.supportedValuesOf('timeZone').filter((z) => z !== 'UTC');

  let site = $state<Naming | null>(null);
  let siteSource = $state<SiteSettings['site_source']>('config');
  let zoneInForce = $state('UTC');
  let siteDirty = $state(false);
  let siteError = $state<string | null>(null);
  let preview = $state<Naming | null>(null);
  let switchConfirm = $state<Confirm>();
  const zones = $derived([
    'UTC',
    ...BROWSER_ZONES,
    ...(zoneInForce === 'UTC' || BROWSER_ZONES.includes(zoneInForce) ? [] : [zoneInForce]),
  ]);

  let settings = $state<SiteSettings | null>(null);
  let defaults = $state<Defaults | null>(null);
  let branding = $state<Branding | null>(null);
  let defaultsDirty = $state(false);
  let brandingDirty = $state(false);
  let defaultsError = $state<string | null>(null);
  let brandingError = $state<string | null>(null);
  let loadError = $state<string | null>(null);
  let busy = $state(false);
  let status = $state('');

  function load(): void {
    get<SiteSettings>('/site/settings')
      .then((s) => {
        loadError = null;
        settings = s;
        siteSource = s.site_source;
        zoneInForce = s.site.timezone;
        if (!siteDirty) site = s.site;
        if (!defaultsDirty) defaults = s.user_defaults;
        if (!brandingDirty) branding = s.branding;
      })
      .catch((e) => (loadError = refusal(e)));
  }

  $effect(() => {
    void app.site; // reloaded on every `site` event, so another admin's change shows here
    load();
  });

  async function openSwitch(): Promise<void> {
    siteError = null;
    try {
      preview = await get<Naming>('/site/import');
      await tick();
      switchConfirm?.open();
    } catch (e) {
      siteError = refusal(e);
    }
  }

  async function doSwitch(): Promise<void> {
    busy = true;
    siteError = null;
    status = '';
    try {
      await send('POST', '/site/import');
      siteDirty = false;
      await app.reloadSite();
      load();
      status = `The name, time zone and location are managed in ${app.appName} now.`;
    } catch (e) {
      siteError = refusal(e);
    } finally {
      busy = false;
    }
  }

  async function saveSite(): Promise<void> {
    busy = true;
    siteError = null;
    status = '';
    try {
      const s = await send<SiteSettings>('PATCH', '/site/settings', {
        site: $state.snapshot(site),
      });
      site = s.site;
      zoneInForce = s.site.timezone;
      siteDirty = false;
      status = 'Name, time zone and location saved.';
    } catch (e) {
      siteError = `Not saved: ${refusal(e)}`;
    } finally {
      busy = false;
    }
  }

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

  const editSite = () => (siteDirty = true);

  // The site's location from this browser, for the admin to save
  // (docs/specs/site-location-from-browser.md). Two places is about 1 km.
  let locating = $state(false);
  const twoPlaces = (x: number) => Number(x.toFixed(2));

  function locationError(e: GeolocationPositionError): string {
    if (e.code === e.PERMISSION_DENIED)
      return 'Location not shared: the browser was not allowed to give it.';
    if (e.code === e.POSITION_UNAVAILABLE) return 'Location unavailable on this device.';
    return 'Location took too long; try again or type it.';
  }

  function useLocation(): void {
    if (locating) return;
    siteError = null;
    locating = true;
    status = 'Asking this browser for its location...';
    navigator.geolocation.getCurrentPosition(
      (p) => {
        locating = false;
        site!.latitude = twoPlaces(p.coords.latitude);
        site!.longitude = twoPlaces(p.coords.longitude);
        editSite();
        status = "Filled in from this device's location. Save to keep it.";
      },
      (e) => {
        locating = false;
        status = '';
        siteError = locationError(e);
      },
      { enableHighAccuracy: false, timeout: 15000, maximumAge: 600000 },
    );
  }

  const editDefaults = () => (defaultsDirty = true);
  const editBranding = () => (brandingDirty = true);
</script>

<section class="card" aria-labelledby="site-settings-heading">
  <h2 id="site-settings-heading">Site</h2>
  {#if loadError}<p role="alert">{loadError}</p>{/if}
  {#if site}
    <fieldset>
      <legend>Name, time zone and location</legend>
      {#if siteSource === 'database'}
        <label class="row">
          Name
          <input type="text" bind:value={site.name} oninput={editSite} />
        </label>
        <label class="row">
          Time zone
          <select bind:value={site.timezone} onchange={editSite}>
            {#each zones as z (z)}<option value={z}>{z}</option>{/each}
          </select>
        </label>
        <label class="row">
          Latitude
          <input
            type="number"
            min="-90"
            max="90"
            step="any"
            bind:value={site.latitude}
            oninput={editSite}
          />
        </label>
        <label class="row">
          Longitude
          <input
            type="number"
            min="-180"
            max="180"
            step="any"
            bind:value={site.longitude}
            oninput={editSite}
          />
        </label>
        <button aria-disabled={locating || undefined} onclick={useLocation}>
          Use this device's location
        </button>
        <p class="small muted">
          Sunrise and sunset events need the latitude and longitude. Set both or neither.
        </p>
        {#if siteError}<p role="alert">{siteError}</p>{/if}
        <button class="primary" disabled={busy} onclick={saveSite}>
          Save name, time zone and location
        </button>
      {:else}
        <p>
          {site.name}, with times shown in {site.timezone}{site.latitude !== null &&
          site.longitude !== null
            ? `, at ${site.latitude}, ${site.longitude}`
            : ''}, from config/sensable.yaml.
        </p>
        {#if siteError}<p role="alert">{siteError}</p>{/if}
        <button disabled={busy} onclick={openSwitch}>
          Manage name, time zone and location in {app.appName}
        </button>
      {/if}
    </fieldset>
  {/if}
  {#if settings}<UnitsRetention {settings} reload={load} />{/if}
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
        Anyone who can reach {app.appName} can read these and the site name, signed in or not. An installed
        app shows a change when its platform next reads them.
      </p>
      <label class="row">
        Description
        <input type="text" bind:value={branding.description} oninput={editBranding} />
      </label>
      <label class="row">
        Theme color
        <input type="color" bind:value={branding.theme_color} oninput={editBranding} />
      </label>
      {#if brandingError}<p role="alert">{brandingError}</p>{/if}
      <button class="primary" disabled={busy} onclick={saveBranding}>Save app details</button>
    </fieldset>
  {/if}
  {#if settings}<AppIcons icons={settings.icons} themeColor={settings.branding.theme_color} />{/if}
  <p role="status">{status}</p>

  <Confirm
    bind:this={switchConfirm}
    id="site-switch"
    title="Manage name, time zone and location in {app.appName}"
    action="Switch"
    onconfirm={doSwitch}
  >
    {#if preview}
      <p>This copies these values into {app.appName}'s database:</p>
      <ul>
        <li>Name: {preview.name}</li>
        <li>Time zone: {preview.timezone}</li>
        <li>Latitude: {preview.latitude ?? 'not set'}</li>
        <li>Longitude: {preview.longitude ?? 'not set'}</li>
      </ul>
      <p>From then on admins change them here, and editing config/sensable.yaml no longer does.</p>
      <p><strong>This is one-way: there is no switch back to the file.</strong></p>
    {/if}
  </Confirm>
</section>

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
  /* The status line stays in the page for screen readers; empty, it takes no room. */
  section > p[role='status']:empty {
    margin: 0;
  }
</style>
