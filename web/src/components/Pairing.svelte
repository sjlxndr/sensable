<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { ApiError, send } from '../lib/api';
  import { countdown, secondsLeft, type JoinEntry } from '../lib/pairing';
  import { app } from '../lib/state.svelte';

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

  const bridge = $derived(app.site?.bridge);
  const left = $derived(bridge?.permit_join ? secondsLeft(bridge.permit_join_end, now) : 0);
  const isOpen = $derived(!!bridge?.permit_join);
  const routers = $derived(
    app.deviceList
      .filter((d) => d.type === 'Router' && d.in_catalog)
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
      () => send('POST', '/bridge/permit-join', { time: seconds, device: through || null }),
      'Joining is open. Put the device in pairing mode now.',
    );
  const closeJoin = () => run(() => send('DELETE', '/bridge/permit-join'), 'Joining is closed.');
  const deviceLabel = (e: JoinEntry) =>
    app.deviceList.find((d) => d.id === e.ieee)?.label ?? e.name ?? e.ieee;
</script>

<section class="card" aria-labelledby="pair">
  <h2 id="pair">Pair devices</h2>
  {#if isOpen}
    <p class="row">
      <span class="badge ok">Joining open</span>
      {#if bridge?.permit_join_end}<span>{countdown(left)} left</span>{/if}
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
      <button class="primary" disabled={busy || !bridge?.mqtt_connected} onclick={openJoin}>
        Open joining
      </button>
    </p>
  {/if}
  <p class="small muted">
    Pair mains-powered devices first: they extend the network for battery devices further away.
    Choosing a router lets only devices in range of that router join.
  </p>
  {#if message}<p class="small" role="status">{message}</p>{/if}

  {#if app.joins.length}
    <h3>Joined since this page opened</h3>
    <ul class="joins">
      {#each app.joins as e (e.ieee)}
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
