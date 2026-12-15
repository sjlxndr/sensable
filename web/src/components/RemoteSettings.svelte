<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Settings stored on the device, changed through device control
     (docs/specs/remote-settings.md, Behavior 8). -->
<script lang="ts">
  import { ApiError, get, send } from '../lib/api';
  import {
    mergeRemote,
    remoteStatusLine,
    requestKey,
    shownValue,
    type RemoteRequest,
    type RemoteSetting,
  } from '../lib/remote';
  import { app } from '../lib/state.svelte';
  import type { Device } from '../lib/types';

  let { device, listed = $bindable([]) }: { device: Device; listed?: string[] } = $props();

  let read = $state<RemoteSetting[]>([]);
  let drafts = $state<Record<string, unknown>>({});
  let busy = $state<string | null>(null);
  let errors = $state<Record<string, string>>({});

  const editable = $derived(!!app.site?.features.control && app.has('operator'));
  const uid = $derived(device.id.replace(/[^A-Za-z0-9_-]/g, '_'));
  // The read follows the id: each read of the device list brings a new copy of the device, and
  // reading the settings again would throw away a choice not yet saved.
  const deviceId = $derived(device.id);

  /** The setting as last read, its value following the device's reports since. */
  const settings = $derived(
    read.map((s) => {
      const p = device.properties.find((q) => q.property === s.key);
      const raw = device.state[s.key];
      if (raw === undefined) return s;
      const value =
        s.type === 'boolean'
          ? raw === p?.value_on
            ? true
            : raw === p?.value_off
              ? false
              : null
          : raw;
      return { ...s, value };
    }),
  );

  $effect(() => {
    void app.resyncs;
    const id = deviceId;
    get<RemoteSetting[]>(`/devices/${encodeURIComponent(id)}/remote-settings`)
      .then((list) => {
        if (id !== deviceId) return;
        read = list;
        listed = list.map((s) => s.key);
        drafts = {};
        errors = {};
      })
      .catch(() => {
        read = [];
        listed = [];
      });
  });

  function latest(s: RemoteSetting): RemoteRequest | null {
    const held = app.remoteRequests[requestKey(device.id, s.key)];
    if (!s.request) return held ?? null;
    return mergeRemote(held, s.request);
  }

  function draft(s: RemoteSetting): unknown {
    return s.key in drafts ? drafts[s.key] : s.value;
  }

  async function save(s: RemoteSetting, ev: SubmitEvent): Promise<void> {
    ev.preventDefault();
    if (busy) return;
    const value = draft(s);
    busy = s.key;
    delete errors[s.key];
    try {
      const r = await send<RemoteRequest>(
        'PUT',
        `/devices/${encodeURIComponent(device.id)}/remote-settings/${encodeURIComponent(s.key)}`,
        { value },
      );
      const k = requestKey(r.device, r.key);
      app.remoteRequests[k] = mergeRemote(app.remoteRequests[k], r);
    } catch (e) {
      errors[s.key] = e instanceof ApiError ? e.detail : String(e);
    } finally {
      busy = null;
    }
  }

  function hint(s: RemoteSetting): string {
    const parts = [];
    if (s.min !== null && s.max !== null) parts.push(`From ${s.min} to ${s.max}`);
    else if (s.min !== null) parts.push(`At least ${s.min}`);
    else if (s.max !== null) parts.push(`At most ${s.max}`);
    if (s.step !== null) parts.push(`in steps of ${s.step}`);
    return parts.join(' ') + (parts.length ? '.' : '');
  }
</script>

{#if settings.length}
  <section aria-labelledby="remote-{uid}">
    <h2 id="remote-{uid}">Settings on the device</h2>
    <div class="card">
      {#if editable}
        {#each settings as s (s.key)}
          {@const r = latest(s)}
          {@const id = `rs-${uid}-${s.key}`}
          <form class="grid-form" onsubmit={(ev) => save(s, ev)}>
            {#if s.type === 'boolean'}
              <label class="row" for={id}>
                <input
                  {id}
                  type="checkbox"
                  checked={draft(s) === true}
                  onchange={(ev) => (drafts[s.key] = (ev.target as HTMLInputElement).checked)}
                  aria-describedby="{id}-status{errors[s.key] ? ` ${id}-error` : ''}"
                />{s.label}
              </label>
            {:else if s.type === 'choice'}
              <label for={id}>{s.label}</label>
              <select
                {id}
                value={draft(s) ?? ''}
                onchange={(ev) => {
                  // An option's value is text; the setting takes the choice it stands for.
                  const v = (ev.target as HTMLSelectElement).value;
                  drafts[s.key] = (s.choices ?? []).find((c) => String(c) === v) ?? null;
                }}
                aria-describedby="{id}-status{errors[s.key] ? ` ${id}-error` : ''}"
              >
                {#if draft(s) === null || draft(s) === undefined}
                  <option value="" disabled>Not reported</option>
                {/if}
                {#each s.choices ?? [] as c (String(c))}
                  <option value={c}>{String(c)}</option>
                {/each}
              </select>
            {:else}
              <label for={id}>{s.label}{s.unit ? ` (${s.unit})` : ''}</label>
              <input
                {id}
                type="number"
                min={s.min ?? undefined}
                max={s.max ?? undefined}
                step={s.step ?? 'any'}
                value={draft(s) ?? ''}
                oninput={(ev) => {
                  const v = (ev.target as HTMLInputElement).valueAsNumber;
                  drafts[s.key] = Number.isNaN(v) ? null : v;
                }}
                aria-describedby="{id}-hint {id}-status{errors[s.key] ? ` ${id}-error` : ''}"
              />
              <span id="{id}-hint" class="small muted">{hint(s)}</span>
            {/if}
            <button type="submit" aria-disabled={busy === s.key}>Save</button>
            <p id="{id}-status" class="small" role="status">
              {r ? (remoteStatusLine(r, app.now) ?? '') : ''}
            </p>
          </form>
          {#if errors[s.key]}
            <div id="{id}-error" class="banner crit" role="alert">{errors[s.key]}</div>
          {/if}
        {/each}
      {:else}
        <dl class="kv">
          {#each settings as s (s.key)}
            <dt>{s.label}</dt>
            <dd>{shownValue(s)}</dd>
          {/each}
        </dl>
      {/if}
    </div>
  </section>
{/if}
