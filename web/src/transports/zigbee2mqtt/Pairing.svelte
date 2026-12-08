<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { ApiError, send } from '../../lib/api';
  import { app } from '../../lib/state.svelte';
  import type { Transport } from '../../lib/types';
  import { countdown, secondsLeft, type JoinEntry } from './pairing';
  import { zigbee2mqtt } from './store.svelte';

  let { transport }: { transport: Transport } = $props();

  const DURATIONS = [
    { s: 60, label: '1 minute' },
    { s: 120, label: '2 minutes' },
    { s: 180, label: '3 minutes' },
    { s: 254, label: '4 minutes (the most Zigbee allows)' },
  ];
  const STATUS: Record<JoinEntry['status'], { text: string; badge: string }> = {
    joined: { text: 'Joined', badge: 'info' },
    interviewing: { text: 'Interviewing', badge: 'info' },
    ready: { text: 'Ready', badge: 'ok' },
    failed: { text: 'Interview failed', badge: 'crit' },
    left: { text: 'Left the network', badge: 'muted' },
  };

  let seconds = $state(120);
  let through = $state('');
  let busy = $state(false);
  let message = $state<string | null>(null);
  let now = $state(Date.now());

  // What the transport's health reports of permit join; `end` is RFC 3339, null while closed.
  const details = $derived(
    transport.details as { permit_join: boolean | null; permit_join_end: string | null },
  );
  const isOpen = $derived(!!details.permit_join);
  const left = $derived(isOpen ? secondsLeft(details.permit_join_end, now) : 0);
  const routers = $derived(
    app.deviceList
      .filter((d) => d.transport === transport.kind && d.type === 'Router' && d.in_catalog)
      .sort((a, b) => a.label.localeCompare(b.label)),
  );

  $effect(() => {
    if (!isOpen) return;
    now = Date.now();
    const t = setInterval(() => (now = Date.now()), 1000);
    return () => clearInterval(t);
  });

  async function run(action: () => Promise<unknown>, done: string): Promise<void> {
    busy = true;
    message = null;
    try {
      await action();
      message = done;
    } catch (e) {
      message = e instanceof ApiError ? e.detail : String(e);
    } finally {
      busy = false;
    }
  }

  const openJoin = () =>
    run(
      () =>
        send('POST', '/transports/zigbee2mqtt/permit-join', {
          time: seconds,
          device: through || null,
        }),
      'Joining is open. Put the device in pairing mode now.',
    );
  const closeJoin = () =>
    run(() => send('DELETE', '/transports/zigbee2mqtt/permit-join'), 'Joining is closed.');
  const deviceLabel = (e: JoinEntry) =>
    app.deviceList.find((d) => d.id === e.device)?.label ?? e.name ?? e.device;
</script>

<section class="card" aria-labelledby="pair">
  <h2 id="pair">Pair devices</h2>
  {#if isOpen}
    <p class="row">
      <span class="badge ok">Joining open</span>
      {#if details.permit_join_end}<span>{countdown(left)} left</span>{/if}
      <button disabled={busy} onclick={closeJoin}>Close now</button>
    </p>
  {:else}
    <div class="fields">
      <label class="row">
        For
        <select bind:value={seconds}>
          {#each DURATIONS as d (d.s)}<option value={d.s}>{d.label}</option>{/each}
        </select>
      </label>
      <label class="row">
        Through
        <select bind:value={through}>
          <option value="">Any router or the coordinator</option>
          {#each routers as r (r.id)}<option value={r.id}>{r.label}</option>{/each}
        </select>
      </label>
    </div>
    <p>
      <button class="primary" disabled={busy} onclick={openJoin}>Open joining</button>
    </p>
  {/if}
  <p class="small muted">
    Pair mains-powered devices first: they extend the network for battery devices further away.
    Choosing a router lets only devices in range of that router join.
  </p>
  {#if message}<p class="small" role="status">{message}</p>{/if}

  {#if zigbee2mqtt.joins.length}
    <h3>Joined since this page opened</h3>
    <ul class="joins">
      {#each zigbee2mqtt.joins as e (e.device)}
        <li class="row spread">
          <span>
            {deviceLabel(e)}
            {#if e.vendor || e.model}<br /><span class="small muted">
                {[e.vendor, e.model].filter(Boolean).join(' ')}{#if e.supported === false}
                  · not supported by Zigbee2MQTT{/if}
              </span>{/if}
          </span>
          <span class="badge {STATUS[e.status].badge}">{STATUS[e.status].text}</span>
        </li>
      {/each}
    </ul>
  {/if}
</section>

<style>
  section {
    margin-bottom: 16px;
  }
  .fields {
    display: grid;
    gap: 8px;
  }
  .joins {
    list-style: none;
    padding: 0;
    display: grid;
    gap: 8px;
  }
</style>
