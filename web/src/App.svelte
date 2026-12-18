<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { undismissed } from './lib/alerts';
  import { reauthenticate } from './lib/api';
  import { applyBranding } from './lib/branding';
  import { navItems } from './lib/nav';
  import { untrack } from 'svelte';
  import { router } from './lib/router.svelte';
  import { app } from './lib/state.svelte';
  import { followTheme } from './lib/theme';
  import VersionStamp from './components/VersionStamp.svelte';
  import Admin from './routes/Admin.svelte';
  import Alerts from './routes/Alerts.svelte';
  import Dashboard from './routes/Dashboard.svelte';
  import Device from './routes/Device.svelte';
  import Devices from './routes/Devices.svelte';
  import Location from './routes/Location.svelte';
  import Settings from './routes/Settings.svelte';

  const device = $derived(router.match('/devices/:id'));
  const loc = $derived(router.match('/locations/:id'));
  const firing = $derived(undismissed(app.alerts, app.now));
  const liveLabel: Record<typeof app.live, string> = {
    live: 'Live',
    connecting: 'Connecting…',
    offline: 'Offline',
    expired: 'Signed out',
  };
  const nav = $derived(navItems(app.has('admin')));

  $effect(() => {
    const n = firing.length;
    document.title = `${n ? `(${n}) ` : ''}${app.site?.name ?? app.appName}`;
  });

  $effect(() => {
    if (app.site) applyBranding(document, app.site.branding, app.site.apple_touch_icon);
  });

  // The system's theme until /me arrives, then the user's (docs/specs/user-prefs.md, rule 8).
  $effect(() => {
    const theme = app.me?.prefs.display.theme ?? 'system';
    untrack(() => followTheme(theme));
  });
</script>

<a class="skip" href="#content">Skip to content</a>

<header class="top">
  <div class="inner row spread">
    <a class="brand" href="/">{app.site?.name ?? app.appName}</a>
    <!-- Before <main> at every width: in this row when wide, a bar at the bottom when narrow
         (docs/specs/devices-page.md). -->
    <nav class="nav" aria-label="Main">
      {#each nav as n (n.href)}
        <a href={n.href} aria-current={router.path === n.href ? 'page' : undefined}>
          {n.label}
          {#if n.href === '/alerts' && firing.length}<span
              class="count"
              aria-label="{firing.length} active"
            >
              {firing.length}
            </span>{/if}
        </a>
      {/each}
    </nav>
    <span class="badge {app.live === 'live' ? 'ok' : 'muted'}" role="status" aria-live="polite">
      {liveLabel[app.live]}
    </span>
  </div>
</header>

<main id="content" tabindex="-1">
  <p class="small" role="status">{app.notice?.path === router.path ? app.notice.text : ''}</p>
  {#if app.sessionExpired}
    <div class="banner warn" role="alert">
      <strong>Your session has expired.</strong>
      <p>Sign in again to keep receiving live updates.</p>
      <p><button class="primary" onclick={reauthenticate}>Sign in</button></p>
    </div>
  {/if}
  {#if app.error}
    <div class="banner crit" role="alert">
      <strong>Can't reach the server.</strong>
      <p>{app.error}</p>
    </div>
  {/if}
  {#each app.site?.transports ?? [] as t (t.kind)}
    {#if !t.connected}
      <div class="banner warn" role="status">
        <strong>{t.title} is disconnected.</strong>
        <p>Showing the last known values.</p>
      </div>
    {:else if t.upstream === 'offline'}
      <div class="banner warn" role="status">
        <strong>{t.title} is offline.</strong>
        <p>Readings will resume when it reconnects.</p>
      </div>
    {/if}
  {/each}
  {#if firing.length && router.path === '/'}
    <a
      class="banner {firing.some((a) => a.severity === 'critical') ? 'crit' : 'warn'} alertlink"
      href="/alerts"
    >
      <strong>{firing.length} active alert{firing.length > 1 ? 's' : ''}</strong>
      <p>
        {firing
          .slice(0, 3)
          .map((a) => `${a.rule_name} (${a.device_label})`)
          .join(' · ')}
      </p>
    </a>
  {/if}

  {#if !app.site && !app.error && !app.sessionExpired}
    <p class="muted">Loading…</p>
  {:else if device}
    <Device id={device.id ?? ''} />
  {:else if loc}
    <Location id={loc.id ?? ''} />
  {:else if router.path === '/devices'}
    <Devices />
  {:else if router.path === '/alerts'}
    <Alerts />
  {:else if router.path === '/settings'}
    <Settings />
  {:else if router.path === '/admin'}
    <Admin />
  {:else}
    <Dashboard />
  {/if}
</main>

<VersionStamp />

<style>
  .top {
    position: sticky;
    top: 0;
    z-index: 5;
    background: var(--surface);
    border-bottom: 1px solid var(--border);
    padding-top: env(safe-area-inset-top);
  }
  .top .inner {
    max-width: 1100px;
    margin: 0 auto;
    padding: 10px 16px;
    flex-wrap: nowrap;
  }
  .brand {
    font-weight: 700;
    color: var(--text);
    text-decoration: none;
    font-size: 1.1rem;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .top .badge {
    flex: none;
  }
  .alertlink {
    display: block;
    text-decoration: none;
  }
  .nav {
    position: fixed;
    bottom: 0;
    left: 0;
    right: 0;
    display: flex;
    justify-content: space-around;
    background: var(--surface);
    border-top: 1px solid var(--border);
    padding-bottom: env(safe-area-inset-bottom);
    z-index: 5;
  }
  /* Each link as wide as its label needs, sharing what is left: equal widths overrun the
     longer labels on a phone. */
  .nav a {
    flex: 1 1 auto;
    min-width: 44px;
    text-align: center;
    padding: 14px 8px;
    color: var(--muted);
    text-decoration: none;
    font-weight: 600;
    min-height: 48px;
    white-space: nowrap;
  }
  .nav a[aria-current='page'] {
    color: var(--accent);
  }
  .count {
    display: inline-block;
    min-width: 1.4em;
    margin-left: 4px;
    border-radius: 999px;
    background: var(--crit);
    color: var(--surface);
    font-size: 0.75rem;
    padding: 0 6px;
  }
  /* Five labels and a count in one row on phones, down to 320 px. */
  @media (max-width: 479px) {
    .nav a {
      font-size: 13px;
      padding: 14px 2px;
    }
    .count {
      margin-left: 2px;
      padding: 0 4px;
    }
  }
  @media (min-width: 900px) {
    .nav {
      position: static;
      flex: 1 1 auto;
      justify-content: flex-start;
      gap: 4px;
      margin: 0 16px;
      border: 0;
      padding: 0;
      background: transparent;
    }
    .nav a {
      flex: none;
      padding: 12px 10px;
      min-height: 44px;
    }
  }
</style>
