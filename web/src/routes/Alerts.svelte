<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { get } from '../lib/api';
  import { ago, dateTime } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { AlertEvent, Page } from '../lib/types';

  let events = $state<AlertEvent[]>([]);
  let cursor = $state<string | null>(null);
  let loading = $state(false);

  async function more(reset = false): Promise<void> {
    loading = true;
    const q = reset || !cursor ? '' : `&cursor=${encodeURIComponent(cursor)}`;
    const p = await get<Page<AlertEvent>>(`/alert-events?limit=50${q}`);
    events = reset ? p.items : [...events, ...p.items];
    cursor = p.next_cursor;
    loading = false;
  }

  $effect(() => {
    void app.alerts.length;
    void more(true);
  });

  const sev = (s: string) => (s === 'critical' ? 'crit' : s === 'warning' ? 'warn' : 'info');
</script>

<h1>Alerts</h1>
<h2>Active</h2>
{#if app.alerts.length}
  <ul class="list">
    {#each app.alerts as a (a.rule_id + a.device_id)}
      <li class="card row spread">
        <div>
          <strong>{a.rule_name}</strong> —
          <a href="/devices/{encodeURIComponent(a.device_id)}">{a.device_label}</a>
          {#if a.location}<span class="muted">({a.location})</span>{/if}
          <div class="muted small">
            {a.state === 'pending' ? 'Pending since' : 'Since'}
            {ago(a.since, app.now)}
          </div>
        </div>
        <span class="badge {a.state === 'pending' ? 'muted' : sev(a.severity)}">
          {a.state === 'pending' ? 'pending' : a.severity}
        </span>
      </li>
    {/each}
  </ul>
{:else}
  <p class="muted">All clear.</p>
{/if}

<h2>History</h2>
<ul class="list">
  {#each events as e (e.id)}
    <li class="card">
      <div class="row spread">
        <strong>{e.title}</strong>
        <span class="badge {e.kind === 'resolved' ? 'ok' : sev(e.severity)}">
          {e.kind === 'resolved' ? 'resolved' : e.severity}
        </span>
      </div>
      <div class="muted small">{e.body} · {dateTime(e.ts, app.site?.timezone, app.clock)}</div>
    </li>
  {:else}
    <li class="muted">No alerts yet.</li>
  {/each}
</ul>
{#if cursor}
  <p><button disabled={loading} onclick={() => more()}>Load more</button></p>
{/if}

<style>
  .list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: grid;
    gap: 8px;
  }
</style>
