<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { onMount, tick } from 'svelte';
  import { send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { panelsOf } from '../lib/locationPanels';
  import { moveBy } from '../lib/locations';
  import { app } from '../lib/state.svelte';
  import type { Panel } from '../lib/types';
  import { PANEL_KINDS } from '../panels/registry';
  import Confirm from './Confirm.svelte';

  /** `start` is the location id to open on; an unknown one, or none, opens on the home page. */
  let { start }: { start: string | null } = $props();

  const MAX_PANELS = 20;
  /** The select value for the home page, which no location id can equal. */
  const HOME = '';

  const kinds = Object.values(PANEL_KINDS);
  const locations = $derived(app.site?.locations ?? []);
  const managed = $derived(app.site?.device_settings_source === 'database');
  // svelte-ignore state_referenced_locally
  let picked = $state(start ?? HOME);
  /** The picked location's id, or HOME when it is the home page or the picked one is gone. */
  const where = $derived(locations.some((l) => l.id === picked) ? picked : HOME);
  const panels = $derived(panelsOf(app.panels, where === HOME ? null : where));

  function placeName(id: string): string {
    return id === HOME ? 'Home page' : (locations.find((l) => l.id === id)?.name ?? id);
  }

  let busy = $state(false);
  let status = $state('');
  let listError = $state<string | null>(null);
  let formError = $state<string | null>(null);
  let removeConfirm = $state<Confirm>();
  let removing = $state<Panel | null>(null);
  let heading = $state<HTMLHeadingElement>();
  let titleInput = $state<HTMLInputElement>();
  let addButton = $state<HTMLButtonElement>();

  /**
   * The panel form: `editing` is the panel's id, or null while adding; `working` is the kind's
   * working settings, which only its fields and its `write` read.
   */
  let form = $state<{
    editing: string | null;
    kind: string;
    title: string;
    location: string;
    working: unknown;
  } | null>(null);

  /** Runs a write and reloads; answers whether it succeeded, putting a refusal in `fail`. */
  async function run(
    fn: () => Promise<unknown>,
    done: string,
    fail: (msg: string | null) => void,
  ): Promise<boolean> {
    busy = true;
    listError = null;
    formError = null;
    status = ''; // a repeated message must change the live region's text to be announced again
    try {
      await fn();
      await app.reloadSite();
      status = done;
      return true;
    } catch (e) {
      fail(refusal(e));
      return false;
    } finally {
      busy = false;
    }
  }

  onMount(() => {
    if (locations.some((l) => l.id === start)) heading?.focus();
  });

  /** Opens the form on a panel of an installed kind, or on the first kind for a new panel. */
  async function openForm(p: Panel | null): Promise<void> {
    formError = null;
    const kind = p ? PANEL_KINDS[p.kind]! : kinds[0]!;
    form = {
      editing: p?.id ?? null,
      kind: kind.kind,
      title: p?.title ?? '',
      location: p ? (p.location_id ?? HOME) : where,
      working: p ? kind.edit(p.settings) : kind.empty(),
    };
    await tick();
    titleInput?.focus();
  }

  /** A kind picked while adding starts from its own empty settings. */
  function pickKind(): void {
    if (form) form.working = PANEL_KINDS[form.kind]!.empty();
  }

  async function closeForm(): Promise<void> {
    const editing = form?.editing;
    form = null;
    await tick();
    (editing ? document.getElementById(`edit-panel-${editing}`) : addButton)?.focus();
  }

  async function save(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (!form) return;
    const f = form;
    const settings = PANEL_KINDS[f.kind]!.write(f.working);
    const body = { location_id: f.location === HOME ? null : f.location, title: f.title, settings };
    let saved: Panel | undefined;
    const ok = await run(
      async () => {
        saved = await (f.editing
          ? send<Panel>('PUT', `/panels/${encodeURIComponent(f.editing)}`, body)
          : send<Panel>('POST', '/panels', { kind: f.kind, ...body }));
      },
      f.location === where
        ? `Saved ${f.title.trim()}.`
        : `Saved ${f.title.trim()} on ${placeName(f.location)}.`,
      (m) => (formError = m),
    );
    if (!ok || !saved) {
      titleInput?.focus();
      return;
    }
    form = null;
    picked = f.location;
    await tick();
    document.getElementById(`edit-panel-${saved.id}`)?.focus();
  }

  async function move(p: Panel, by: -1 | 1): Promise<void> {
    const url =
      where === HOME ? '/panel-order' : `/locations/${encodeURIComponent(where)}/panel-order`;
    const ids = moveBy(
      panels.map((x) => x.id),
      p.id,
      by,
    );
    await run(
      () => send('PUT', url, { ids }),
      `Moved ${p.title} ${by < 0 ? 'up' : 'down'}.`,
      (m) => (listError = m),
    );
    await tick();
    // The row moved; keep focus on the button that was pressed, or its partner at either end.
    const same = document.getElementById(`${by < 0 ? 'up' : 'down'}-panel-${p.id}`);
    const other = document.getElementById(`${by < 0 ? 'down' : 'up'}-panel-${p.id}`);
    ((same as HTMLButtonElement | null)?.disabled ? other : same)?.focus();
  }

  async function askRemove(p: Panel): Promise<void> {
    removing = p;
    await tick();
    removeConfirm?.open();
  }

  async function remove(): Promise<void> {
    const p = removing;
    if (!p) return;
    await run(
      () => send('DELETE', `/panels/${encodeURIComponent(p.id)}`),
      `Removed ${p.title}.`,
      (m) => (listError = m),
    );
    await tick();
    heading?.focus();
  }
</script>

<section class="card" aria-labelledby="edit-panels-heading">
  <h2 id="edit-panels-heading" tabindex="-1" bind:this={heading}>Edit panels</h2>
  {#if !managed}
    <p class="muted">
      Panels are set in config/sensable.yaml until device settings are managed in {app.appName}.
    </p>
  {:else}
    <div class="row">
      <label for="panels-of">Show panels of</label>
      <select
        id="panels-of"
        value={where}
        disabled={form !== null}
        onchange={(e) => (picked = e.currentTarget.value)}
      >
        <option value={HOME}>Home page</option>
        {#each locations as l (l.id)}
          <option value={l.id}>{l.name}</option>
        {/each}
      </select>
    </div>
    <p>
      <a href={where === HOME ? '/' : `/locations/${encodeURIComponent(where)}`}>
        View {placeName(where)}
      </a>
    </p>
    <ul class="panels">
      {#each panels as p, i (p.id)}
        <li class="row spread">
          <span>
            {p.title}
            {#if !p.available}<span class="small muted">(unavailable)</span>{/if}
          </span>
          <span class="row">
            <button
              id="up-panel-{p.id}"
              aria-label="Move {p.title} up"
              disabled={busy || i === 0}
              onclick={() => move(p, -1)}
            >
              ↑
            </button>
            <button
              id="down-panel-{p.id}"
              aria-label="Move {p.title} down"
              disabled={busy || i === panels.length - 1}
              onclick={() => move(p, 1)}
            >
              ↓
            </button>
            {#if p.installed}
              <button
                id="edit-panel-{p.id}"
                aria-label="Edit {p.title}"
                disabled={busy}
                onclick={() => openForm(p)}
              >
                Edit
              </button>
            {/if}
            <button aria-label="Remove {p.title}" disabled={busy} onclick={() => askRemove(p)}>
              Remove
            </button>
          </span>
        </li>
      {:else}
        <li class="muted">No panels.</li>
      {/each}
    </ul>
    {#if listError}<div class="banner crit" role="alert">{listError}</div>{/if}

    {#if form}
      {@const kind = PANEL_KINDS[form.kind]!}
      <form
        class="grid-form"
        onsubmit={save}
        aria-label={form.editing ? `Edit ${form.title || 'panel'}` : 'Add panel'}
      >
        <label for="panel-title">Title</label>
        <input
          id="panel-title"
          bind:this={titleInput}
          bind:value={form.title}
          maxlength="60"
          autocomplete="off"
          aria-describedby={formError ? 'panel-error' : undefined}
        />
        <label for="panel-location">Location</label>
        <select id="panel-location" bind:value={form.location}>
          <option value={HOME}>None (home page)</option>
          {#each locations as l (l.id)}
            <option value={l.id}>{l.name}</option>
          {/each}
        </select>
        {#if !form.editing}
          <label for="panel-kind">Kind</label>
          <select id="panel-kind" bind:value={form.kind} onchange={pickKind}>
            {#each kinds as k (k.kind)}
              <option value={k.kind}>{k.label}</option>
            {/each}
          </select>
        {/if}
        <kind.Fields bind:working={form.working} adding={!form.editing} {busy} />
        {#if formError}<div id="panel-error" class="banner crit" role="alert">{formError}</div>{/if}
        <div class="row">
          <button class="primary" type="submit" disabled={busy}>Save panel</button>
          <button type="button" disabled={busy} onclick={closeForm}>Cancel</button>
        </div>
      </form>
    {:else if kinds.length}
      <p>
        <button
          bind:this={addButton}
          disabled={busy || panels.length >= MAX_PANELS}
          onclick={() => openForm(null)}
        >
          Add panel
        </button>
      </p>
    {:else}
      <p class="muted">No panel kind is installed.</p>
    {/if}
    <p class="small" role="status">{status}</p>
  {/if}

  <Confirm
    bind:this={removeConfirm}
    id="remove-panel"
    title="Remove {removing?.title ?? 'panel'}?"
    action="Remove"
    onconfirm={remove}
  >
    <p>Its readings stay; only the panel goes.</p>
  </Confirm>
</section>

<style>
  .panels {
    list-style: none;
    padding: 0;
    margin: 0 0 12px;
    display: grid;
    gap: 6px;
  }
  .grid-form {
    display: grid;
    gap: 6px;
    max-width: 28rem;
    margin-bottom: 12px;
  }
</style>
