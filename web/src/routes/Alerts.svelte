<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ackInForce } from '../lib/alerts';
  import { ApiError, get, send } from '../lib/api';
  import { ago, dateTime } from '../lib/format';
  import { app } from '../lib/state.svelte';
  import type { Alert, AlertAck, AlertEvent, Page } from '../lib/types';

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

  const SPANS: [string, string][] = [
    ['', 'until it clears'],
    ['1h', '1 hour'],
    ['4h', '4 hours'],
    ['1d', '1 day'],
  ];
  const key = (a: Alert) => `${a.rule_id}|${a.device_id}`;
  let spans = $state<Record<string, string>>({});
  let errors = $state<Record<string, string>>({});
  let busy = $state<Record<string, boolean>>({});
  let status = $state('');
  const when = (iso: string) => dateTime(iso, app.site?.timezone, app.clock);
  const acknowledged = (k: AlertAck) =>
    `Acknowledged ${when(k.at)}` +
    (k.by ? ` by ${k.by}` : '') +
    (k.until ? `, until ${when(k.until)}` : '');

  function replace(a: Alert, next: Alert): void {
    app.alerts = app.alerts.map((x) => (key(x) === key(a) ? next : x));
  }

  const control = (a: Alert, what: 'ack' | 'unack') => `${what}-${a.rule_id}-${a.device_id}`;
  const named = (a: Alert) => `${a.rule_name} on ${a.device_label}`;

  /** Run the request; on success show its result, announce ``done`` and focus the control that
   * replaced the one used; on a refusal show the reason and read the alerts again. */
  async function act(
    a: Alert,
    run: () => Promise<Alert>,
    done: string,
    next: 'ack' | 'unack',
  ): Promise<void> {
    const k = key(a);
    busy[k] = true;
    try {
      replace(a, await run());
    } catch (e) {
      if (!(e instanceof ApiError)) throw e;
      errors[k] = e.detail;
      void app.refreshAlerts();
      return;
    } finally {
      busy[k] = false;
    }
    delete errors[k];
    status = done;
    await tick();
    document.getElementById(control(a, next))?.focus();
  }

  const ids = (a: Alert) => ({ rule_id: a.rule_id, device_id: a.device_id });
  const acknowledge = (a: Alert) =>
    act(
      a,
      () => send<Alert>('POST', '/alerts/ack', { ...ids(a), for: spans[key(a)] || null }),
      `Acknowledged ${named(a)}.`,
      'unack',
    );
  const withdraw = (a: Alert) =>
    act(
      a,
      async () => {
        await send<void>('POST', '/alerts/unack', ids(a));
        return { ...a, acknowledged: null };
      },
      `Withdrew the acknowledgement of ${named(a)}.`,
      'ack',
    );
</script>

<h1>Alerts</h1>
<h2>Active</h2>
<p class="sr-only" role="status">{status}</p>
{#if app.alerts.length}
  <ul class="list">
    {#each app.alerts as a (a.rule_id + a.device_id)}
      {@const ack = ackInForce(a, app.now)}
      <li class="card row spread">
        <div>
          <strong>{a.rule_name}</strong> —
          <a href="/devices/{encodeURIComponent(a.device_id)}">{a.device_label}</a>
          {#if a.location}<span class="muted">({a.location})</span>{/if}
          <div class="muted small">
            {a.state === 'pending' ? 'Pending since' : 'Since'}
            {ago(a.since, app.now)}
          </div>
          {#if ack}
            <div class="small">{acknowledged(ack)}</div>
          {/if}
          {#if a.state === 'firing' && app.has('operator')}
            <div class="row ack">
              {#if ack}
                <button
                  id={control(a, 'unack')}
                  disabled={busy[key(a)]}
                  aria-label="Withdraw acknowledgement of {a.rule_name} on {a.device_label}"
                  onclick={() => withdraw(a)}
                >
                  Withdraw acknowledgement
                </button>
              {:else}
                <label>
                  For
                  <select
                    aria-label="For how long to acknowledge {a.rule_name} on {a.device_label}"
                    bind:value={() => spans[key(a)] ?? '', (v) => (spans[key(a)] = v)}
                  >
                    {#each SPANS as [value, text] (value)}
                      <option {value}>{text}</option>
                    {/each}
                  </select>
                </label>
                <button
                  id={control(a, 'ack')}
                  disabled={busy[key(a)]}
                  aria-label="Acknowledge {a.rule_name} on {a.device_label}"
                  onclick={() => acknowledge(a)}
                >
                  Acknowledge
                </button>
              {/if}
            </div>
          {/if}
          {#if errors[key(a)]}
            <p class="error small" role="alert">{errors[key(a)]}</p>
          {/if}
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
  .ack {
    gap: 8px;
    margin-top: 4px;
    flex-wrap: wrap;
  }
  .list {
    list-style: none;
    padding: 0;
    margin: 0;
    display: grid;
    gap: 8px;
  }
</style>
