<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, get, send } from '../lib/api';
  import { moveBy, parentChoices } from '../lib/locations';
  import { app } from '../lib/state.svelte';
  import type { Location, LocationImport } from '../lib/types';

  const locs = $derived(app.site?.locations ?? []);
  const managed = $derived(app.site?.locations_source === 'database');
  const nameOf = (id: string | null) => locs.find((l) => l.id === id)?.name ?? null;

  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let preview = $state<LocationImport | null>(null);
  let dialog = $state<HTMLDialogElement>();
  let opener = $state<HTMLButtonElement>();
  let cancel = $state<HTMLButtonElement>();
  let newName = $state('');
  let newParent = $state('');
  let newInput = $state<HTMLInputElement>();
  let editing = $state<string | null>(null);
  let editName = $state('');
  let editParent = $state('');
  let editInput = $state<HTMLInputElement>();

  const detail = (e: unknown) => (e instanceof ApiError ? e.detail : String(e));

  /** Runs a write, then reloads the site; returns whether it succeeded. */
  async function act(fn: () => Promise<unknown>, done: string): Promise<boolean> {
    busy = true;
    error = null;
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      await fn();
      await app.reloadSite();
      status = done;
      return true;
    } catch (e) {
      error = detail(e);
      return false;
    } finally {
      busy = false;
    }
  }

  async function openSwitch(): Promise<void> {
    error = null;
    try {
      preview = await get<LocationImport>('/locations/import');
      await tick();
      dialog?.showModal();
      cancel?.focus(); // not the irreversible Switch
    } catch (e) {
      error = detail(e);
    }
  }

  async function doSwitch(): Promise<void> {
    // Close first: the page behind a modal is inert, so its status and alert would go unheard.
    dialog?.close();
    const ok = await act(
      () => send('POST', '/locations/import'),
      'Locations are managed in zbui now.',
    );
    if (ok) {
      await tick();
      newInput?.focus();
    }
  }

  async function add(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const ok = await act(
      () => send('POST', '/locations', { name: newName, parent: newParent || null }),
      `Added ${newName.trim()}.`,
    );
    if (ok) {
      newName = '';
      newParent = '';
    }
    newInput?.focus();
  }

  async function move(l: Location, by: -1 | 1): Promise<void> {
    const ids = moveBy(
      locs.map((x) => x.id),
      l.id,
      by,
    );
    await act(
      () => send('PUT', '/locations/order', { ids }),
      `Moved ${l.name} ${by < 0 ? 'up' : 'down'}.`,
    );
    await tick();
    // The row moved; keep focus on the button that was pressed, or its partner at either end.
    const same = document.getElementById(`loc-${by < 0 ? 'up' : 'down'}-${l.id}`);
    const other = document.getElementById(`loc-${by < 0 ? 'down' : 'up'}-${l.id}`);
    ((same as HTMLButtonElement | null)?.disabled ? other : same)?.focus();
  }

  async function startEdit(l: Location): Promise<void> {
    editing = l.id;
    editName = l.name;
    editParent = l.parent ?? '';
    error = null;
    await tick();
    editInput?.focus();
  }

  async function stopEdit(id: string): Promise<void> {
    editing = null;
    await tick();
    document.getElementById(`loc-edit-${id}`)?.focus();
  }

  async function save(e: SubmitEvent, l: Location): Promise<void> {
    e.preventDefault();
    const ok = await act(
      () =>
        send('PATCH', `/locations/${encodeURIComponent(l.id)}`, {
          name: editName,
          parent: editParent || null,
        }),
      `Saved ${editName.trim()}.`,
    );
    if (ok) await stopEdit(l.id);
    else editInput?.focus();
  }

  async function remove(l: Location): Promise<void> {
    const ok = await act(
      () => send('DELETE', `/locations/${encodeURIComponent(l.id)}`),
      `Deleted ${l.name}.`,
    );
    if (ok) newInput?.focus();
  }
</script>

<section class="card" aria-labelledby="locations-heading">
  <h2 id="locations-heading">Locations</h2>
  {#if managed}
    <p class="small muted">
      Locations are managed here. The <code>locations</code> list and each device's
      <code>location</code> in config/zbui.yaml no longer set them; alert rules there still name locations
      by id.
    </p>
  {:else}
    <p class="small muted">
      Locations come from config/zbui.yaml. Manage them here instead to add, rename, reorder and
      delete them, and to set each device's location from its page.
    </p>
  {/if}

  <ul class="locs">
    {#each locs as l, i (l.id)}
      <li>
        {#if editing === l.id}
          <form class="edit" onsubmit={(e) => save(e, l)} aria-label="Edit {l.name}">
            <label for="loc-name-{l.id}">Name</label>
            <input
              id="loc-name-{l.id}"
              bind:this={editInput}
              bind:value={editName}
              maxlength="60"
              autocomplete="off"
              aria-describedby={error ? 'loc-error' : undefined}
            />
            <label for="loc-parent-{l.id}">Parent</label>
            <select id="loc-parent-{l.id}" bind:value={editParent}>
              <option value="">None (top level)</option>
              {#each parentChoices(locs, l.id) as p (p.id)}
                <option value={p.id}>{p.name}</option>
              {/each}
            </select>
            <div class="row">
              <button class="primary" type="submit" disabled={busy}>Save</button>
              <button type="button" onclick={() => stopEdit(l.id)} disabled={busy}>Cancel</button>
            </div>
          </form>
        {:else}
          <div class="row spread">
            <span>
              {l.name} <code class="small">{l.id}</code>
              {#if l.parent}<span class="small muted">in {nameOf(l.parent) ?? l.parent}</span>{/if}
            </span>
            {#if managed}
              <span class="row">
                <button
                  id="loc-up-{l.id}"
                  aria-label="Move {l.name} up"
                  disabled={busy || i === 0}
                  onclick={() => move(l, -1)}
                >
                  ↑
                </button>
                <button
                  id="loc-down-{l.id}"
                  aria-label="Move {l.name} down"
                  disabled={busy || i === locs.length - 1}
                  onclick={() => move(l, 1)}
                >
                  ↓
                </button>
                <button
                  id="loc-edit-{l.id}"
                  aria-label="Edit {l.name}"
                  disabled={busy}
                  onclick={() => startEdit(l)}
                >
                  Edit
                </button>
                <button aria-label="Delete {l.name}" disabled={busy} onclick={() => remove(l)}>
                  Delete
                </button>
              </span>
            {/if}
          </div>
        {/if}
      </li>
    {:else}
      <li class="muted">No locations yet.</li>
    {/each}
  </ul>

  {#if managed}
    <form class="add" onsubmit={add}>
      <label for="loc-new">New location</label>
      <input
        id="loc-new"
        bind:this={newInput}
        bind:value={newName}
        maxlength="60"
        autocomplete="off"
        aria-describedby={error ? 'loc-error' : undefined}
      />
      <label for="loc-new-parent">Inside</label>
      <select id="loc-new-parent" bind:value={newParent}>
        <option value="">None (top level)</option>
        {#each parentChoices(locs, null) as p (p.id)}
          <option value={p.id}>{p.name}</option>
        {/each}
      </select>
      <button class="primary" type="submit" disabled={busy}>Add location</button>
    </form>
  {:else}
    <p>
      <button bind:this={opener} onclick={openSwitch}>Manage locations in zbui</button>
    </p>
  {/if}

  {#if error}<div id="loc-error" class="banner crit" role="alert">{error}</div>{/if}
  <p class="small" role="status">{status}</p>

  <dialog bind:this={dialog} aria-labelledby="switch-heading" onclose={() => opener?.focus()}>
    <h3 id="switch-heading">Manage locations in zbui</h3>
    {#if preview}
      <p>
        This copies {preview.locations} locations and {preview.devices} device locations from config/zbui.yaml
        into zbui's database. From then on zbui sets them, and editing the file no longer changes them.
      </p>
      <p><strong>This is one-way: there is no switch back to the file.</strong></p>
      {#if preview.unresolved.length}
        <p>
          These <code>devices</code> entries match no paired device, so their location is not copied:
        </p>
        <ul>
          {#each preview.unresolved as key (key)}<li><code>{key}</code></li>{/each}
        </ul>
      {/if}
    {/if}
    <div class="row">
      <button class="primary" disabled={busy} onclick={doSwitch}>Switch</button>
      <button bind:this={cancel} disabled={busy} onclick={() => dialog?.close()}>Cancel</button>
    </div>
  </dialog>
</section>

<style>
  .locs {
    list-style: none;
    padding: 0;
    margin: 0 0 12px;
    display: grid;
    gap: 6px;
  }
  .edit,
  .add {
    display: grid;
    gap: 6px;
    max-width: 28rem;
  }
  dialog {
    max-width: 32rem;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    background: var(--surface);
    color: var(--text);
  }
  dialog::backdrop {
    background: rgba(0, 0, 0, 0.4);
  }
</style>
