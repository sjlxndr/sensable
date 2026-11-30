<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { send } from '../lib/api';
  import { writeSettings } from '../lib/chartPanel';
  import {
    lineDevices,
    lineProperties,
    propertyText,
    refusal,
    shadeDevices,
  } from '../lib/deviceSettings';
  import { moveBy } from '../lib/locations';
  import { app } from '../lib/state.svelte';
  import type { ChartSettings, Location, Panel } from '../lib/types';
  import Confirm from './Confirm.svelte';

  /** `panels` are the location's, in order. */
  let { location, panels }: { location: Location; panels: Panel[] } = $props();

  const MAX_PANELS = 20;
  const MAX_LINES = 16;

  const devices = $derived(lineDevices(app.deviceList));
  const appliances = $derived(shadeDevices(app.deviceList));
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
  let addLineButton = $state<HTMLButtonElement>();

  /**
   * A line in the form. `held` is an unavailable line the panel holds: it is shown, sent back
   * as it was, and can only be removed.
   */
  interface FormLine {
    key: number;
    device: string;
    property: string;
    label: string;
    held: boolean;
  }
  let keys = 0;

  /** The panel form: `editing` is the panel's id, or null while adding. */
  let form = $state<{
    editing: string | null;
    kind: Panel['kind'];
    title: string;
    location: string;
    lines: FormLine[];
    /** Devices to shade, in order. */
    shade: string[];
  } | null>(null);
  /** Names of the shade entries the edited panel holds, for those no longer offered. */
  let heldNames = $state<Record<string, string>>({});
  const offered = $derived(new Set(appliances.map((d) => d.id)));
  const heldShade = $derived((form?.shade ?? []).filter((d) => !offered.has(d)));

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

  function formLines(st: ChartSettings): FormLine[] {
    return st.lines.map((l) => ({
      key: keys++,
      device: l.device,
      property: l.property,
      label: l.label ?? '',
      held: !l.available,
    }));
  }

  function newLine(): FormLine {
    const first = devices[0];
    return {
      key: keys++,
      device: first?.id ?? '',
      property: first ? (lineProperties(first)[0]?.property ?? '') : '',
      label: '',
      held: false,
    };
  }

  async function openForm(p: Panel | null): Promise<void> {
    formError = null;
    const st = p?.settings;
    heldNames = Object.fromEntries((st?.shade ?? []).map((x) => [x.device, x.name ?? x.device]));
    form = {
      editing: p?.id ?? null,
      kind: 'chart',
      title: p?.title ?? '',
      location: p?.location_id ?? location.id,
      lines: st ? formLines(st) : [newLine()],
      shade: st ? st.shade.map((x) => x.device) : [],
    };
    await tick();
    titleInput?.focus();
  }

  async function closeForm(): Promise<void> {
    const editing = form?.editing;
    form = null;
    await tick();
    (editing ? document.getElementById(`edit-panel-${editing}`) : addButton)?.focus();
  }

  /** A new device keeps the line's property where it reports it as numeric. */
  function pickDevice(line: FormLine): void {
    const choices = lineProperties(app.devices[line.device]!);
    if (!choices.some((p) => p.property === line.property))
      line.property = choices[0]?.property ?? '';
  }

  async function addLine(): Promise<void> {
    if (!form) return;
    form.lines.push(newLine());
    await tick();
    document.getElementById(`line-${form.lines.length - 1}-device`)?.focus();
  }

  /** Focus goes to the row that took the removed one's place, else to the row above, else Add. */
  async function removeLine(i: number): Promise<void> {
    if (!form) return;
    form.lines.splice(i, 1);
    await tick();
    const row =
      document.getElementById(`line-row-${i}`) ?? document.getElementById(`line-row-${i - 1}`);
    (row?.querySelector<HTMLElement>('select, button') ?? addLineButton)?.focus();
  }

  function toggleShade(device: string, on: boolean): void {
    if (!form) return;
    form.shade = on ? [...form.shade, device] : form.shade.filter((d) => d !== device);
  }

  async function removeShade(device: string): Promise<void> {
    toggleShade(device, false);
    await tick();
    document.getElementById('shade-fieldset')?.querySelector<HTMLElement>('input, button')?.focus();
  }

  async function save(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    if (!form) return;
    const f = form;
    const settings = writeSettings({
      lines: f.lines.map((l) => ({
        device: l.device,
        property: l.property,
        label: l.label.trim() ? l.label : null,
        available: !l.held,
      })),
      shade: f.shade.map((d) => ({ device: d, name: null, available: true })),
    });
    const body = { location_id: f.location, title: f.title, settings };
    let saved: Panel | undefined;
    const ok = await run(
      async () => {
        saved = await (f.editing
          ? send<Panel>('PUT', `/panels/${encodeURIComponent(f.editing)}`, body)
          : send<Panel>('POST', '/panels', { kind: f.kind, ...body }));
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
          {#if !p.available}<span class="small muted">(no line available)</span>{/if}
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
      {#if !form.editing}
        <label for="panel-kind">Kind</label>
        <select id="panel-kind" bind:value={form.kind}>
          <option value="chart">Chart</option>
        </select>
      {/if}
      <fieldset class="lines">
        <legend>Lines</legend>
        {#each form.lines as line, i (line.key)}
          <div id="line-row-{i}" class="line">
            {#if line.held}
              <span>
                {app.devices[line.device]?.label ?? line.device}
                {line.property}{line.label ? ` "${line.label}"` : ''}
                <span class="small muted">(unavailable)</span>
              </span>
            {:else}
              <label for="line-{i}-device">Line {i + 1} device</label>
              <select
                id="line-{i}-device"
                bind:value={line.device}
                onchange={() => pickDevice(line)}
              >
                {#each devices as d (d.id)}
                  <option value={d.id}>{d.label}</option>
                {/each}
              </select>
              <label for="line-{i}-property">Line {i + 1} property</label>
              <select id="line-{i}-property" bind:value={line.property}>
                {#each lineProperties(app.devices[line.device]!) as p (p.property)}
                  <option value={p.property}>{propertyText(p)}</option>
                {/each}
              </select>
              <label for="line-{i}-label">Line {i + 1} label</label>
              <input
                id="line-{i}-label"
                bind:value={line.label}
                maxlength="60"
                autocomplete="off"
                placeholder={app.devices[line.device]?.label}
              />
            {/if}
            <button type="button" disabled={busy} onclick={() => removeLine(i)}>
              Remove line {i + 1}
            </button>
          </div>
        {/each}
        <p>
          <button
            type="button"
            bind:this={addLineButton}
            disabled={busy || form.lines.length >= MAX_LINES || !devices.length}
            onclick={addLine}
          >
            Add line
          </button>
        </p>
      </fieldset>
      <fieldset id="shade-fieldset">
        <legend>Shade while running</legend>
        {#each appliances as d (d.id)}
          <label class="check">
            <input
              type="checkbox"
              checked={form.shade.includes(d.id)}
              onchange={(e) => toggleShade(d.id, (e.currentTarget as HTMLInputElement).checked)}
            />
            {d.designation?.name} ({d.label})
          </label>
        {/each}
        {#each heldShade as dev (dev)}
          <div class="row">
            <span>{heldNames[dev] ?? dev} <span class="small muted">(unavailable)</span></span>
            <button type="button" disabled={busy} onclick={() => removeShade(dev)}>
              Remove shaded {heldNames[dev] ?? dev}
            </button>
          </div>
        {/each}
        {#if !appliances.length && !heldShade.length}
          <p class="small muted">
            No device carries a designation. Give one to a plug on its device page.
          </p>
        {/if}
      </fieldset>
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
  fieldset {
    display: grid;
    gap: 6px;
    border: 1px solid var(--border);
    border-radius: var(--radius);
    padding: 8px 12px;
    margin: 6px 0;
  }
  .line {
    display: grid;
    gap: 6px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--border);
  }
  .line button {
    justify-self: start;
  }
  .check {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 44px;
  }
  .check input {
    width: 20px;
    height: 20px;
  }
</style>
