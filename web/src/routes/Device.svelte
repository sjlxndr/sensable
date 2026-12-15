<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { SvelteSet } from 'svelte/reactivity';
  import Chart from '../components/Chart.svelte';
  import DeviceLocation from '../components/DeviceLocation.svelte';
  import DeviceAlerts from '../components/DeviceAlerts.svelte';
  import DeviceFirmware from '../components/DeviceFirmware.svelte';
  import DeviceSettings from '../components/DeviceSettings.svelte';
  import FirmwarePill from '../components/FirmwarePill.svelte';
  import PropertyName from '../components/PropertyName.svelte';
  import RemoteSettings from '../components/RemoteSettings.svelte';
  import Properties from '../components/Properties.svelte';
  import RenameDevice from '../components/RenameDevice.svelte';
  import Rules from '../components/Rules.svelte';
  import TimeRange from '../components/TimeRange.svelte';
  import { DESIGNATION_TYPES } from '../designations/registry';
  import { ApiError, get, send } from '../lib/api';
  import { GRACE_MS, latestFor, statusLine, type Intent } from '../lib/commands';
  import {
    ago,
    dateTime,
    extraState,
    formatValue,
    historyCharts,
    label,
    linkQuality,
  } from '../lib/format';
  import { router } from '../lib/router.svelte';
  import { app } from '../lib/state.svelte';
  import type { AlertEvent, Page, Property } from '../lib/types';

  let { id }: { id: string } = $props();

  const device = $derived(app.devices[id]);
  // The owning transport while it is enabled, and its web code while that is installed.
  const transport = $derived(device && app.transportOf(device));
  const TransportAdmin = $derived(
    device && app.can(device, 'maintenance')
      ? app.transportModuleOf(device)?.DeviceAdmin
      : undefined,
  );
  const hours = $derived(app.rangeHours);
  // Which property the shared dew point / absolute humidity chart shows; the first by default.
  let measure = $state<string | null>(null);
  let events = $state<AlertEvent[]>([]);
  let raw = $state<string | null>(null);
  let busy = $state<string | null>(null);
  let message = $state<string | null>(null);
  let removeMessage = $state<string | null>(null);
  let removeFailed = $state(false);

  const measured = $derived(
    (device?.properties ?? []).filter(
      (p) =>
        p.access & 1 &&
        p.category !== 'config' &&
        !p.diagnostic &&
        ['numeric', 'binary'].includes(p.type),
    ),
  );
  const charts = $derived(historyCharts(measured));
  const diagnostics = $derived(
    (device?.properties ?? []).filter(
      (p) => p.access & 1 && (p.diagnostic || p.category === 'diagnostic'),
    ),
  );
  // Settings Sensable can change have a section of their own; the rest stay in Current values.
  let listed = $state<string[]>([]);
  // The properties that have rules, as the Automation rules section last read them.
  let ruled = $state<string[]>([]);
  const settings = $derived(
    (device?.properties ?? []).filter(
      (p) => p.category === 'config' && !listed.includes(p.property),
    ),
  );
  const controls = $derived(
    app.site?.features.control && app.has('operator') && device && app.can(device, 'commands')
      ? (device.properties ?? []).filter((p) => p.writable && p.type === 'binary' && !p.category)
      : [],
  );
  // When the page last looked at the clock for its command lines; moved by the deadline reads.
  let clock = $state(Date.now());
  // Each intent and deadline the page has already read again for, so it reads once per deadline.
  const deadlinesRead = new SvelteSet<string>();
  const shown = $derived(
    device ? controls.map((p) => latestFor(app.commands, device.id, p.property)) : [],
  );

  // One read of `GET /commands` 5 s after each pending intent's deadline
  // (docs/specs/command-tracking.md, Behavior 18).
  $effect(() => {
    const timers: ReturnType<typeof setTimeout>[] = [];
    for (const it of shown) {
      if (it?.status !== 'pending' || !it.deadline) continue;
      const key = `${it.id} ${it.deadline}`;
      if (deadlinesRead.has(key)) continue;
      const wait = Math.max(0, Date.parse(it.deadline) + GRACE_MS - Date.now());
      timers.push(
        setTimeout(() => {
          deadlinesRead.add(key);
          clock = Date.now();
          void app.loadCommands();
        }, wait),
      );
    }
    return () => timers.forEach(clearTimeout);
  });

  const lqi = $derived(linkQuality(device?.state.linkquality));
  const canRemove = $derived(
    !!app.site?.features.pairing &&
      app.has('admin') &&
      device?.in_catalog &&
      app.can(device, 'remove'),
  );

  $effect(() => {
    void id;
    measure = null;
  });

  $effect(() => {
    void id;
    get<Page<AlertEvent>>(`/alert-events?device_id=${encodeURIComponent(id)}&limit=20`)
      .then((p) => (events = p.items))
      .catch(() => (events = []));
  });

  async function loadRaw(): Promise<void> {
    const p = await get<Page<{ ts: string; payload: unknown }>>(
      `/devices/${encodeURIComponent(id)}/messages?limit=10`,
    );
    raw = JSON.stringify(p.items, null, 2);
  }

  async function toggle(p: Property): Promise<void> {
    if (!device) return;
    const on = device.state[p.property] === p.value_on;
    const value = on ? p.value_off : p.value_on;
    const turn = on ? 'off' : 'on';
    const ask =
      controls[0]?.property === p.property
        ? `Turn ${device.label} ${turn}?`
        : `Turn ${label(p, p.property)} ${turn} for ${device.label}?`;
    if (!confirm(ask)) return;
    busy = p.property;
    message = null;
    try {
      const r = await send<{ intent: Intent | null }>(
        'POST',
        `/devices/${encodeURIComponent(id)}/commands`,
        { property: p.property, value },
      );
      if (r.intent) app.holdCommand(r.intent);
    } catch (e) {
      message = e instanceof ApiError ? e.detail : String(e);
    } finally {
      busy = null;
    }
  }

  async function remove(force: boolean): Promise<void> {
    if (!device) return;
    const title = transport!.title;
    const ask = force
      ? `Force remove ${device.label}? This only deletes it from ${title}. The device keeps ` +
        'its network key and can still talk on the network until you factory reset it.'
      : `Remove ${device.label} from ${title}? To use it again, you will have to pair it again.`;
    if (!confirm(ask)) return;
    busy = 'remove';
    removeMessage = null;
    try {
      await send('DELETE', `/devices/${encodeURIComponent(id)}${force ? '?force=true' : ''}`);
      router.go('/');
    } catch (e) {
      removeFailed = e instanceof ApiError && e.status === 502;
      removeMessage = e instanceof ApiError ? e.detail : String(e);
    } finally {
      busy = null;
    }
  }
</script>

{#if !device}
  <h1>Device not found</h1>
  <p><a href="/">Back to dashboard</a></p>
{:else}
  <p class="small"><a href="/">← Dashboard</a></p>
  <div class="row spread">
    <h1>{device.label}</h1>
    <span class="row">
      {#if device.availability === 'offline'}<span class="badge crit">Offline</span>
      {:else if device.availability === 'online'}<span class="badge ok">Online</span>{/if}
      <FirmwarePill
        firmware={device.firmware}
        href={app.can(device, 'firmware') ? '#fw' : undefined}
      />
    </span>
  </div>
  <p class="muted small">
    {[device.vendor, device.model].filter(Boolean).join(' ') || 'Unknown model'}
    {#if device.location}· {device.location.name}{/if}
    · seen {ago(device.last_seen, app.now)}
    {#if !transport}· <strong>{device.transport} is not enabled</strong>
    {:else if !device.in_catalog}· <strong>not in {transport.title}'s device list</strong>{/if}
  </p>

  {#if controls.length}
    <section class="card" aria-labelledby="ctl">
      <h2 id="ctl">Control</h2>
      {#each controls as p, i (p.property)}
        {@const on = device.state[p.property] === p.value_on}
        {@const it = shown[i]}
        <button
          class:primary={!on}
          aria-pressed={on}
          disabled={busy === p.property || device.availability === 'offline'}
          onclick={() => toggle(p)}
        >
          {label(p, p.property)}: {on ? 'On' : 'Off'} — turn {on ? 'off' : 'on'}
        </button>
        <p class="small" role="status">{it ? statusLine(it, p, clock, app.appName) : ''}</p>
        {#if ruled.includes(p.property)}
          <p class="small muted">
            Automation rules control this; a change here lasts only while no rule holds.
          </p>
        {/if}
      {/each}
      {#if message}<p class="small" role="status">{message}</p>{/if}
    </section>
  {/if}

  <section aria-labelledby="hist">
    <div class="row spread">
      <h2 id="hist">History</h2>
      <TimeRange />
    </div>
    <div class="grid charts">
      {#each charts as c (c.key)}
        {@const p = c.properties.find((q) => q.property === measure) ?? c.properties[0]!}
        <Chart
          deviceId={device.id}
          property={p.property}
          title={label(p, p.property)}
          calculated={p.derived}
          uid={c.key}
          {hours}
          step={p.type === 'binary'}
          actions={c.properties.length > 1 ? measures : undefined}
        />
        {#snippet measures()}
          <div class="row" role="group" aria-label="Humidity measure">
            {#each c.properties as q (q.property)}
              <button
                aria-pressed={p === q}
                class:primary={p === q}
                onclick={() => (measure = q.property)}
              >
                {label(q, q.property)}
              </button>
            {/each}
          </div>
        {/snippet}
      {:else}
        <p class="muted">This device reports no numeric measurements.</p>
      {/each}
    </div>
  </section>

  <section aria-labelledby="now">
    <h2 id="now">Current values</h2>
    <div class="card">
      <dl class="kv">
        {#each [...measured, ...diagnostics, ...settings] as p (p.property)}
          {#if device.state[p.property] !== undefined && p.property !== 'linkquality'}
            <dt><PropertyName name={label(p, p.property)} calculated={p.derived} /></dt>
            <dd>{formatValue(p, device.state[p.property], app.tempUnit)}</dd>
          {/if}
        {/each}
        {#each extraState(device) as [k, v] (k)}
          <dt>{k}</dt>
          <dd>{formatValue(undefined, v, app.tempUnit)}</dd>
        {/each}
        {#if lqi}
          <dt>Link quality</dt>
          <dd>{lqi.text} ({lqi.level})</dd>
        {/if}
      </dl>
    </div>
  </section>

  <Rules {device} bind:ruled />
  <RemoteSettings {device} bind:listed />

  <section aria-labelledby="ev">
    <h2 id="ev">Recent alerts</h2>
    {#if events.length}
      <ul class="card events">
        {#each events as e (e.id)}
          <li>
            <span class="muted small">{dateTime(e.ts, app.site?.timezone, app.clock)}</span>
            {e.title}
          </li>
        {/each}
      </ul>
    {:else}
      <p class="muted">None.</p>
    {/if}
  </section>

  <DeviceFirmware {device} />

  <section aria-labelledby="info">
    <h2 id="info">Device</h2>
    <div class="card">
      <dl class="kv">
        <dt>Friendly name</dt>
        <dd>{device.friendly_name}</dd>
        <dt>Device ID</dt>
        <dd>{device.id}</dd>
        <dt>Transport</dt>
        <dd>
          {#if transport}
            {transport.title}
            {#if transport.experimental}<span class="badge warn">Experimental</span>{/if}
          {:else}
            {device.transport}, not enabled
          {/if}
        </dd>
        <dt>Type</dt>
        <dd>{device.type ?? '—'}</dd>
        <dt>Power</dt>
        <dd>{device.power_source ?? '—'}</dd>
        {#if device.description}<dt>Description</dt>
          <dd>{device.description}</dd>{/if}
        {#if device.designation}
          {@const type = DESIGNATION_TYPES[device.designation.kind]!}
          {@const kindId = device.designation.device_kind}
          <dt>
            {type.kinded ? (app.kinds.find((k) => k.id === kindId)?.name ?? kindId) : type.term}
          </dt>
          <dd>{type.describe(device, device.designation, app.tempUnit)}</dd>
        {/if}
      </dl>
      {#if app.has('admin') && device.in_catalog && app.site?.locations_source === 'database'}
        <DeviceLocation {device} />
      {/if}
      {#if app.has('admin') && device.in_catalog && app.can(device, 'rename')}
        <RenameDevice {device} />
      {/if}
      {#if app.has('admin') && device.in_catalog && TransportAdmin}
        <!-- A fresh instance per device: a running request stays with the device it was sent for. -->
        {#key device.id}<TransportAdmin {device} />{/key}
      {/if}
      {#if app.has('admin') && device.in_catalog && app.site?.device_settings_source === 'database'}
        <!-- A fresh instance per device: its fields keep an edit across reloads of this device. -->
        {#key device.id}<DeviceSettings {device} />{/key}
      {/if}
      {#if app.has('admin') && device.in_catalog && app.site?.alerts_source === 'database'}
        {#key device.id}<DeviceAlerts {device} />{/key}
      {/if}
      {#if app.has('admin') && app.can(device, 'raw_messages')}
        <p><button onclick={loadRaw}>Show raw messages</button></p>
        {#if raw}<pre>{raw}</pre>{/if}
      {/if}
      {#if canRemove}
        <p class="row">
          <button disabled={busy === 'remove'} onclick={() => remove(false)}>Remove device</button>
          {#if removeFailed}
            <button disabled={busy === 'remove'} onclick={() => remove(true)}>Force remove</button>
          {/if}
        </p>
        {#if removeMessage}
          <p class="small" role="status">
            {removeMessage}
            {#if removeFailed}
              A battery device may be asleep: wake it (press its button) and try again. Force remove
              deletes it from {transport!.title} only, and the device keeps its network key until it is
              factory reset.
            {/if}
          </p>
        {/if}
      {/if}
    </div>
  </section>
  <!-- A fresh instance per device: an edit in progress stays with the device it was made on. -->
  {#key device.id}<Properties {device} />{/key}
{/if}

<style>
  .charts {
    grid-template-columns: repeat(auto-fill, minmax(min(100%, 420px), 1fr));
  }
  .events {
    list-style: none;
    margin: 0;
    display: grid;
    gap: 6px;
  }
</style>
