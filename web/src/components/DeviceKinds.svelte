<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- The Admin page's Device kinds section (docs/specs/designation-kinds.md, Behavior 18). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { DESIGNATION_TYPES } from '../designations/registry';
  import { send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { app } from '../lib/state.svelte';
  import type { DeviceKind } from '../lib/types';

  const managed = $derived(app.site?.device_settings_source === 'database');
  const builtIn = $derived(
    Object.values(DESIGNATION_TYPES)
      .filter((t) => !t.kinded)
      .map((t) => t.label),
  );

  let status = $state('');
  let error = $state<string | null>(null);
  let busy = $state(false);
  let newName = $state('');
  let newInput = $state<HTMLInputElement>();
  let editing = $state<string | null>(null);
  let editName = $state('');
  let editInput = $state<HTMLInputElement>();

  const use = (n: number) =>
    n === 0 ? 'Used by no devices' : n === 1 ? 'Used by 1 device' : `Used by ${n} devices`;
  const path = (k: DeviceKind) => `/device-kinds/${encodeURIComponent(k.id)}`;

  /** Runs a write, then reloads the site and its kinds; returns whether it succeeded. */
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
      error = refusal(e);
      return false;
    } finally {
      busy = false;
    }
  }

  async function add(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (await act(() => send('POST', '/device-kinds', { name: newName }), 'Kind added.')) {
      newName = '';
    }
    newInput?.focus();
  }

  async function startRename(k: DeviceKind): Promise<void> {
    editing = k.id;
    editName = k.name;
    error = null;
    await tick();
    editInput?.focus();
  }

  async function stopRename(id: string): Promise<void> {
    editing = null;
    await tick();
    document.getElementById(`kind-rename-${id}`)?.focus();
  }

  async function rename(e: SubmitEvent, k: DeviceKind): Promise<void> {
    e.preventDefault();
    const ok = await act(() => send('PATCH', path(k), { name: editName }), 'Kind renamed.');
    if (ok) await stopRename(k.id);
    else editInput?.focus();
  }

  async function remove(k: DeviceKind): Promise<void> {
    if (await act(() => send('DELETE', path(k)), 'Kind removed.')) newInput?.focus();
  }
</script>

{#if managed}
  <section class="card" aria-labelledby="kinds-heading">
    <h2 id="kinds-heading">Device kinds</h2>
    <p class="small muted">
      Kinds you add here are offered in each device's Designation, and charts shade the periods a
      device of a kind is on.
    </p>
    {#if builtIn.length}
      <p class="small">Built in: {builtIn.join(', ')}.</p>
    {/if}

    <ul class="kinds">
      {#each app.kinds as k (k.id)}
        <li>
          {#if editing === k.id}
            <form class="edit" onsubmit={(e) => rename(e, k)} aria-label="Rename {k.name}">
              <label for="kind-name-{k.id}">Name</label>
              <input
                id="kind-name-{k.id}"
                bind:this={editInput}
                bind:value={editName}
                maxlength="40"
                autocomplete="off"
                aria-describedby={error ? 'kinds-error' : undefined}
              />
              <div class="row">
                <button class="primary" type="submit" disabled={busy}>Save</button>
                <button type="button" onclick={() => stopRename(k.id)} disabled={busy}>
                  Cancel
                </button>
              </div>
            </form>
          {:else}
            <div>
              {k.name}
              <span id="kind-use-{k.id}" class="small muted">{use(k.used_by)}</span>
            </div>
            <div class="row">
              <button
                id="kind-rename-{k.id}"
                aria-label="Rename {k.name}"
                disabled={busy}
                onclick={() => startRename(k)}
              >
                Rename
              </button>
              <button
                aria-label="Remove {k.name}"
                aria-describedby={k.used_by ? `kind-use-${k.id}` : undefined}
                disabled={busy || k.used_by > 0}
                onclick={() => remove(k)}
              >
                Remove
              </button>
            </div>
          {/if}
        </li>
      {:else}
        <li class="muted">No kinds yet.</li>
      {/each}
    </ul>

    <form class="add" onsubmit={add}>
      <label for="kind-new">New kind</label>
      <input
        id="kind-new"
        bind:this={newInput}
        bind:value={newName}
        maxlength="40"
        autocomplete="off"
        aria-describedby={error ? 'kinds-error' : undefined}
      />
      <button class="primary" type="submit" disabled={busy}>Add a kind</button>
    </form>

    {#if error}<div id="kinds-error" class="banner crit" role="alert">{error}</div>{/if}
    <p class="small" role="status">{status}</p>
  </section>
{/if}

<style>
  .kinds {
    list-style: none;
    padding: 0;
    margin: 0 0 12px;
    display: grid;
    gap: 12px;
  }
  .kinds > li {
    display: grid;
    gap: 6px;
  }
  .edit,
  .add {
    display: grid;
    gap: 6px;
    max-width: 28rem;
  }
</style>
