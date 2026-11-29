<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { send } from '../lib/api';
  import {
    compareDevices,
    compareProperties,
    panelProperties,
    propertyText,
    refusal,
  } from '../lib/deviceSettings';
  import { moveBy } from '../lib/locations';
  import { router } from '../lib/router.svelte';
  import { app } from '../lib/state.svelte';
  import type { Device, Panel } from '../lib/types';
  import Confirm from './Confirm.svelte';

  let { device }: { device: Device } = $props();

  const base = $derived(`/devices/${encodeURIComponent(device.id)}`);
  const choices = $derived(panelProperties(device));
  const others = $derived(compareDevices(app.deviceList, device.id));

  let busy = $state(false);
  let status = $state('');
  let hideError = $state<string | null>(null);
  let staleError = $state<string | null>(null);
  let listError = $state<string | null>(null);
  let formError = $state<string | null>(null);
  let hideConfirm = $state<Confirm>();
  let removeConfirm = $state<Confirm>();
  let removing = $state<Panel | null>(null);
  let panelsHeading = $state<HTMLHeadingElement>();
  let titleInput = $state<HTMLInputElement>();
  let addButton = $state<HTMLButtonElement>();

  // Follows the device until edited; a reload after a save resets it to the stored value.
  let stale = $derived(device.stale_after ?? '');

  /** The panel form: `editing` is the panel's id, or null while adding. */
  let form = $state<{
    editing: string | null;
    title: string;
    property: string;
    above: string;
    compareDevice: string;
    compareProperty: string;
  } | null>(null);
  const formCompare = $derived(others.find((d) => d.id === form?.compareDevice));

  /** Runs a write and reloads; answers whether it succeeded, putting a refusal in `fail`. */
  async function run(
    fn: () => Promise<unknown>,
    done: string,
    fail: (msg: string | null) => void,
  ): Promise<boolean> {
    busy = true;
    fail(null);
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

  async function hide(): Promise<void> {
    const name = device.label;
    const ok = await run(
      () => send('PATCH', `${base}/settings`, { hidden: true }),
      '',
      (m) => (hideError = m),
    );
    if (!ok) return;
    router.go('/');
    app.notice = { path: '/', text: `${name} is hidden. Unhide it from Settings.` };
    await tick();
    document.getElementById('content')?.focus();
  }

  async function saveStale(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const value = stale.trim() || null;
    await run(
      () => send('PATCH', `${base}/settings`, { stale_after: value }),
      value ? `Stale after set to ${value}.` : 'Stale after uses the site default.',
      (m) => (staleError = m),
    );
  }

  async function openForm(p: Panel | null): Promise<void> {
    formError = null;
    form = p
      ? {
          editing: p.id,
          title: p.title,
          property: p.property,
          above: String(p.above),
          compareDevice: p.compare?.device_id ?? '',
          compareProperty: p.compare?.property ?? '',
        }
      : {
          editing: null,
          title: '',
          property: choices[0]?.property ?? '',
          above: '0',
          compareDevice: '',
          compareProperty: '',
        };
    await tick();
    titleInput?.focus();
  }

  async function closeForm(): Promise<void> {
    const editing = form?.editing;
    form = null;
    await tick();
    (editing ? document.getElementById(`panel-edit-${editing}`) : addButton)?.focus();
  }

  function pickCompare(): void {
    if (!form) return;
    const props = formCompare ? compareProperties(formCompare) : [];
    if (!props.some((p) => p.property === form!.compareProperty))
      form.compareProperty = props[0]?.property ?? '';
  }

  async function savePanel(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (!form) return;
    const f = form;
    const body = {
      kind: 'cycles',
      title: f.title,
      property: f.property,
      above: f.above.trim() === '' ? 0 : Number(f.above),
      ...(f.compareDevice
        ? { compare: { device_id: f.compareDevice, property: f.compareProperty } }
        : {}),
    };
    let saved: Panel | undefined;
    const ok = await run(
      async () => {
        saved = await send<Panel>(
          f.editing ? 'PUT' : 'POST',
          f.editing ? `${base}/panels/${encodeURIComponent(f.editing)}` : `${base}/panels`,
          body,
        );
      },
      `Saved ${f.title.trim()}.`,
      (m) => (formError = m),
    );
    if (!ok || !saved) {
      titleInput?.focus();
      return;
    }
    form = null;
    await tick();
    document.getElementById(`panel-edit-${saved.id}`)?.focus();
  }

  async function move(p: Panel, by: -1 | 1): Promise<void> {
    const ids = moveBy(
      device.panels.map((x) => x.id),
      p.id,
      by,
    );
    await run(
      () => send('PUT', `${base}/panel-order`, { ids }),
      `Moved ${p.title} ${by < 0 ? 'up' : 'down'}.`,
      (m) => (listError = m),
    );
    await tick();
    // The row moved; keep focus on the button that was pressed, or its partner at either end.
    const same = document.getElementById(`panel-${by < 0 ? 'up' : 'down'}-${p.id}`);
    const other = document.getElementById(`panel-${by < 0 ? 'down' : 'up'}-${p.id}`);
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
      () => send('DELETE', `${base}/panels/${encodeURIComponent(p.id)}`),
      `Removed ${p.title}.`,
      (m) => (listError = m),
    );
    await tick();
    panelsHeading?.focus();
  }
</script>

<div class="settings">
  <h3>Settings</h3>
  <p>
    <button disabled={busy} onclick={() => hideConfirm?.open()}>Hide device</button>
  </p>
  {#if hideError}<div class="banner crit" role="alert">{hideError}</div>{/if}

  <form class="grid-form" onsubmit={saveStale}>
    <label for="stale-after">Stale after</label>
    <input
      id="stale-after"
      bind:value={stale}
      autocomplete="off"
      placeholder={app.site?.stale_after_default ?? ''}
      aria-describedby="stale-after-hint{staleError ? ' stale-after-error' : ''}"
    />
    <span id="stale-after-hint" class="small muted">
      For example 30m, 2h or 1d. Blank uses the site default:
      {app.site?.stale_after_default ?? 'none'}.
    </span>
    <button type="submit" disabled={busy}>Save stale after</button>
  </form>
  {#if staleError}<div id="stale-after-error" class="banner crit" role="alert">
      {staleError}
    </div>{/if}

  <h3 id="panels-heading" tabindex="-1" bind:this={panelsHeading}>Panels</h3>
  <ul class="panels">
    {#each device.panels as p, i (p.id)}
      <li class="row spread">
        <span>{p.title} <code class="small">{p.property}</code></span>
        <span class="row">
          <button
            id="panel-up-{p.id}"
            aria-label="Move {p.title} up"
            disabled={busy || i === 0}
            onclick={() => move(p, -1)}
          >
            ↑
          </button>
          <button
            id="panel-down-{p.id}"
            aria-label="Move {p.title} down"
            disabled={busy || i === device.panels.length - 1}
            onclick={() => move(p, 1)}
          >
            ↓
          </button>
          <button
            id="panel-edit-{p.id}"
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
      onsubmit={savePanel}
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
      <label for="panel-property">Property</label>
      <select id="panel-property" bind:value={form.property}>
        {#each choices as p (p.property)}
          <option value={p.property}>{propertyText(p)}</option>
        {/each}
      </select>
      <label for="panel-above">
        On above{#if device.properties.find((p) => p.property === form?.property)?.unit}
          ({device.properties.find((p) => p.property === form?.property)?.unit}){/if}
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
        disabled={busy || device.panels.length >= 20}
        onclick={() => openForm(null)}
      >
        Add panel
      </button>
    </p>
  {/if}
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={hideConfirm}
    id="hide-device"
    title="Hide {device.label}?"
    action="Hide"
    onconfirm={hide}
  >
    <p>It leaves the dashboard and raises no alerts while hidden. Unhide it from Settings.</p>
  </Confirm>
  <Confirm
    bind:this={removeConfirm}
    id="remove-panel"
    title="Remove {removing?.title ?? 'panel'}?"
    action="Remove"
    onconfirm={remove}
  >
    <p>Its readings stay; only the panel goes.</p>
  </Confirm>
</div>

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
