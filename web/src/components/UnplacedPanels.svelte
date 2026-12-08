<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type { Panel } from '../lib/types';
  import { PANEL_KINDS } from '../panels/registry';
  import Confirm from './Confirm.svelte';

  const unplaced = $derived(app.panels.filter((p) => !p.placed));
  const managed = $derived(app.site?.device_settings_source === 'database');
  const locations = $derived(app.site?.locations ?? []);

  let busy = $state(false);
  let status = $state('');
  let error = $state<string | null>(null);
  let heading = $state<HTMLHeadingElement>();
  let removeConfirm = $state<Confirm>();
  let removing = $state<Panel | null>(null);
  /** The location picked for each panel, by panel id. */
  let target = $state<Record<string, string>>({});

  async function run(fn: () => Promise<unknown>, done: string): Promise<void> {
    busy = true;
    error = null;
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      await fn();
      await app.reloadSite();
      status = done;
    } catch (e) {
      error = refusal(e);
    } finally {
      busy = false;
    }
    await tick();
    heading?.focus();
  }

  async function move(p: Panel): Promise<void> {
    const to = target[p.id] ?? locations[0]?.id ?? '';
    const name = locations.find((l) => l.id === to)?.name ?? to;
    // An admin reads every installed panel's settings, unavailable entries included.
    const kind = PANEL_KINDS[p.kind]!;
    const settings = kind.write(kind.edit(p.settings));
    await run(
      () =>
        send('PUT', `/panels/${encodeURIComponent(p.id)}`, {
          location_id: to,
          title: p.title,
          settings,
        }),
      `Moved ${p.title} to ${name}.`,
    );
  }

  async function askRemove(p: Panel): Promise<void> {
    removing = p;
    await tick();
    removeConfirm?.open();
  }

  async function remove(): Promise<void> {
    const p = removing;
    if (!p) return;
    await run(() => send('DELETE', `/panels/${encodeURIComponent(p.id)}`), `Removed ${p.title}.`);
  }
</script>

<section class="card" aria-labelledby="unplaced-heading">
  <h2 id="unplaced-heading" tabindex="-1" bind:this={heading}>Panels with a missing location</h2>
  {#if unplaced.length}
    <p class="small muted">
      These panels name a location that does not exist, so no page shows them.
      {#if managed}Move each to a location, or remove it.{:else}Give each a location that exists in
        config/sensable.yaml, or remove it there.{/if}
    </p>
  {/if}
  <ul class="unplaced">
    {#each unplaced as p (p.id)}
      <li>
        <span>{p.title} <span class="small muted">(names <code>{p.location_id}</code>)</span></span>
        {#if managed}
          <span class="row">
            {#if p.installed}
              <label class="sr-only" for="unplaced-to-{p.id}">Location for {p.title}</label>
              <select
                id="unplaced-to-{p.id}"
                value={target[p.id] ?? locations[0]?.id ?? ''}
                onchange={(e) => (target[p.id] = (e.currentTarget as HTMLSelectElement).value)}
              >
                {#each locations as l (l.id)}
                  <option value={l.id}>{l.name}</option>
                {/each}
              </select>
              <button
                aria-label="Move {p.title}"
                disabled={busy || !locations.length}
                onclick={() => move(p)}
              >
                Move
              </button>
            {/if}
            <button aria-label="Remove {p.title}" disabled={busy} onclick={() => askRemove(p)}>
              Remove
            </button>
          </span>
        {/if}
      </li>
    {:else}
      <li class="muted">None.</li>
    {/each}
  </ul>
  {#if error}<div class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={removeConfirm}
    id="remove-unplaced-panel"
    title="Remove {removing?.title ?? 'panel'}?"
    action="Remove"
    onconfirm={remove}
  >
    <p>Its readings stay; only the panel goes.</p>
  </Confirm>
</section>

<style>
  .unplaced {
    list-style: none;
    padding: 0;
    margin: 0 0 12px;
    display: grid;
    gap: 8px;
  }
  .unplaced li {
    display: flex;
    flex-wrap: wrap;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
  }
</style>
