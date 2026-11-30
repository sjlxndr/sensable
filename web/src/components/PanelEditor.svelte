<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { send } from '../lib/api';
  import {
    compareDevices,
    compareProperties,
    panelDevices,
    panelProperties,
    propertyText,
    refusal,
  } from '../lib/deviceSettings';
  import { moveBy } from '../lib/locations';
  import { app } from '../lib/state.svelte';
  import type { Location, Panel } from '../lib/types';
  import Confirm from './Confirm.svelte';

  /** `panels` are the location's, in order. */
  let { location, panels }: { location: Location; panels: Panel[] } = $props();

  const MAX_PANELS = 20;

  const devices = $derived(panelDevices(app.deviceList));
  const locations = $derived(app.site?.locations ?? []);

  let busy = $state(false);
  let status = $state('');
  let listError = $state<string | null>(null);
  let formError = $state<string | null>(null);
  let removeConfirm = $state<Confirm>();
  let removing = $state<Panel | null>(null);
  let heading = $state<HTMLHeadingElement>();
  let titleInput = $state<HTMLInputElement>();
  let addButton = $state<HTMLButtonElement>();

  /** The panel form: `editing` is the panel's id, or null while adding. */
  let form = $state<{
    editing: string | null;
    title: string;
    location: string;
    device: string;
    property: string;
    above: number | null;
    compareDevice: string;
    compareProperty: string;
  } | null>(null);
  const formDevice = $derived(app.devices[form?.device ?? '']);
  const choices = $derived(formDevice ? panelProperties(formDevice) : []);
  const unit = $derived(choices.find((p) => p.property === form?.property)?.unit);
  const others = $derived(compareDevices(app.deviceList, form?.device ?? ''));
  const formCompare = $derived(others.find((d) => d.id === form?.compareDevice));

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

  async function openForm(p: Panel | null): Promise<void> {
    formError = null;
    const st = p?.settings;
    if (p) {
      form = {
        editing: p.id,
        title: p.title,
        location: p.location_id,
        device: st?.device ?? '',
        property: st?.property ?? '',
        above: st?.above ?? 0,
        compareDevice: st?.compare?.device ?? '',
        compareProperty: st?.compare?.property ?? '',
      };
    } else {
      const first = devices[0];
      form = {
        editing: null,
        title: '',
        location: location.id,
        device: first?.id ?? '',
        property: first ? (panelProperties(first)[0]?.property ?? '') : '',
        above: 0,
        compareDevice: '',
        compareProperty: '',
      };
    }
    await tick();
    titleInput?.focus();
  }

  async function closeForm(): Promise<void> {
    const editing = form?.editing;
    form = null;
    await tick();
    (editing ? document.getElementById(`edit-panel-${editing}`) : addButton)?.focus();
  }

  /** A new device keeps the property where it has one, and drops a compare with itself. */
  function pickDevice(): void {
    if (!form) return;
    if (!choices.some((p) => p.property === form!.property))
      form.property = choices[0]?.property ?? '';
    if (form.compareDevice === form.device) {
      form.compareDevice = '';
      form.compareProperty = '';
    }
  }

  function pickCompare(): void {
    if (!form) return;
    const props = formCompare ? compareProperties(formCompare) : [];
    if (!props.some((p) => p.property === form!.compareProperty))
      form.compareProperty = props[0]?.property ?? '';
  }

  async function save(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (!form) return;
    const f = form;
    const settings = {
      device: f.device,
      property: f.property,
      ...(f.above === null ? {} : { above: f.above }),
      ...(f.compareDevice
        ? { compare: { device: f.compareDevice, property: f.compareProperty } }
        : {}),
    };
    const body = { location_id: f.location, title: f.title, settings };
    let saved: Panel | undefined;
    const ok = await run(
      async () => {
        saved = await (f.editing
          ? send<Panel>('PUT', `/panels/${encodeURIComponent(f.editing)}`, body)
          : send<Panel>('POST', '/panels', { kind: 'cycles', ...body }));
      },
      f.location === location.id
        ? `Saved ${f.title.trim()}.`
        : `Saved ${f.title.trim()} on ${locations.find((l) => l.id === f.location)?.name ?? f.location}.`,
      (m) => (formError = m),
    );
    if (!ok || !saved) {
      titleInput?.focus();
      return;
    }
    form = null;
    await tick();
    // A panel saved on another location leaves this page, so focus goes to the list instead.
    (document.getElementById(`edit-panel-${saved.id}`) ?? heading)?.focus();
  }

  async function move(p: Panel, by: -1 | 1): Promise<void> {
    const ids = moveBy(
      panels.map((x) => x.id),
      p.id,
      by,
    );
    await run(
      () => send('PUT', `/locations/${encodeURIComponent(location.id)}/panel-order`, { ids }),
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
  <ul class="panels">
    {#each panels as p, i (p.id)}
      <li class="row spread">
        <span>
          {p.title}
          {#if !p.available}<span class="small muted">(device unavailable)</span>{/if}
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
          <button
            id="edit-panel-{p.id}"
            aria-label="Edit {p.title}"
            disabled={busy}
            onclick={() => openForm(p)}
          >
            Edit
          </button>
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
        {#each locations as l (l.id)}
          <option value={l.id}>{l.name}</option>
        {/each}
      </select>
      <label for="panel-device">Device</label>
      <select id="panel-device" bind:value={form.device} onchange={pickDevice}>
        {#each devices as d (d.id)}
          <option value={d.id}>{d.label}</option>
        {/each}
      </select>
      <label for="panel-property">Property</label>
      <select id="panel-property" bind:value={form.property}>
        {#each choices as p (p.property)}
          <option value={p.property}>{propertyText(p)}</option>
        {/each}
      </select>
      <label for="panel-above">
        On above{#if unit}&nbsp;({unit}){/if}
      </label>
      <input id="panel-above" type="number" step="any" bind:value={form.above} />
      <label for="panel-compare">Compare with</label>
      <select id="panel-compare" bind:value={form.compareDevice} onchange={pickCompare}>
        <option value="">None</option>
        {#each others as d (d.id)}
          <option value={d.id}>{d.label}</option>
        {/each}
      </select>
      {#if formCompare}
        <label for="panel-compare-property">Compare property</label>
        <select id="panel-compare-property" bind:value={form.compareProperty}>
          {#each compareProperties(formCompare) as p (p.property)}
            <option value={p.property}>{propertyText(p)}</option>
          {/each}
        </select>
      {/if}
      {#if formError}<div id="panel-error" class="banner crit" role="alert">{formError}</div>{/if}
      <div class="row">
        <button class="primary" type="submit" disabled={busy}>Save panel</button>
        <button type="button" disabled={busy} onclick={closeForm}>Cancel</button>
      </div>
    </form>
  {:else}
    <p>
      <button
        bind:this={addButton}
        disabled={busy || panels.length >= MAX_PANELS}
        onclick={() => openForm(null)}
      >
        Add panel
      </button>
    </p>
  {/if}
  <p class="small" role="status">{status}</p>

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
