<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Each property's resolved spec and its layer; an admin overrides it (docs/specs/transports.md). -->
<script lang="ts">
  import { tick } from 'svelte';
  import { ApiError, send } from '../lib/api';
  import { app } from '../lib/state.svelte';
  import type { Device, Property, PropertyField } from '../lib/types';

  let { device }: { device: Device } = $props();

  const LAYER: Record<Property['source'], string> = {
    'self-description': 'Device',
    inference: 'Inferred',
    derived: 'Derived',
  };
  const TYPES = ['numeric', 'binary', 'enum', 'text'] as const;
  // Each field an override may set, its label, and whether it may be overridden to none.
  const FIELDS: { key: PropertyField; label: string; nullable: boolean }[] = [
    { key: 'label', label: 'Label', nullable: true },
    { key: 'unit', label: 'Unit', nullable: true },
    { key: 'type', label: 'Type', nullable: false },
    { key: 'category', label: 'Category', nullable: true },
    { key: 'value_min', label: 'Minimum', nullable: true },
    { key: 'value_max', label: 'Maximum', nullable: true },
    { key: 'value_step', label: 'Step', nullable: true },
    { key: 'value_on', label: 'On value', nullable: true },
    { key: 'value_off', label: 'Off value', nullable: true },
    { key: 'values', label: 'Values', nullable: true },
    { key: 'settable', label: 'Settable', nullable: false },
  ];
  const NUMBERS = new Set<PropertyField>(['value_min', 'value_max', 'value_step']);
  // The JSON type each of value_on, value_off and the entries of values is sent as.
  type Kind = 'text' | 'number' | 'boolean';
  type OnOff = 'value_on' | 'value_off';
  interface Entry {
    id: number;
    text: string;
    kind: 'text' | 'number';
  }

  const canEdit = $derived(app.has('admin') && device.in_catalog);
  let editing = $state<string | null>(null);
  // Per field: whether the override sets it, and the text in its control.
  let overridden = $state<Partial<Record<PropertyField, boolean>>>({});
  let text = $state<Partial<Record<PropertyField, string>>>({});
  let kinds = $state<Record<OnOff, Kind>>({ value_on: 'text', value_off: 'text' });
  let entries = $state<Entry[]>([]);
  let nextEntry = 0;
  const entryInputs: Record<number, HTMLInputElement> = {};
  let addButton = $state<HTMLButtonElement>();
  let busy = $state(false);
  let error = $state<string | null>(null);
  let status = $state('');
  const editButtons: Record<string, HTMLButtonElement> = {};

  const editedProp = $derived(device.properties.find((p) => p.property === editing) ?? null);
  const name = (p: Property) => p.label ?? p.name;

  function shown(v: unknown): string {
    if (v === null || v === undefined) return '';
    if (Array.isArray(v)) return v.map((x) => String(x)).join(', ');
    return String(v);
  }

  function resolved(p: Property, key: PropertyField): unknown {
    return key === 'settable' ? p.writable : p[key];
  }

  // The value a field would have without the form setting it: from below a stored override.
  function inherited(p: Property, key: PropertyField): unknown {
    return p.override && key in p.override ? p.below?.[key] : resolved(p, key);
  }

  function kindOf(v: unknown): Kind {
    if (typeof v === 'number') return 'number';
    if (typeof v === 'boolean') return 'boolean';
    return 'text';
  }

  function entry(v: unknown): Entry {
    return { id: nextEntry++, text: shown(v), kind: kindOf(v) === 'number' ? 'number' : 'text' };
  }

  function range(p: Property): string {
    if (p.values?.length) return p.values.map(String).join(', ');
    if (p.type === 'binary' && p.value_on !== undefined)
      return `${shown(p.value_on)} / ${shown(p.value_off)}`;
    if (p.value_min != null || p.value_max != null)
      return `${shown(p.value_min)} to ${shown(p.value_max)}`;
    return '—';
  }

  function layer(p: Property): string {
    return p.override ? `Override, over ${LAYER[p.source]}` : LAYER[p.source];
  }

  async function edit(p: Property): Promise<void> {
    editing = p.property;
    error = null;
    status = '';
    const over = p.override ?? {};
    overridden = Object.fromEntries(FIELDS.map((f) => [f.key, f.key in over]));
    text = Object.fromEntries(FIELDS.map((f) => [f.key, shown(resolved(p, f.key))]));
    kinds = { value_on: kindOf(p.value_on), value_off: kindOf(p.value_off) };
    entries = (p.values ?? []).map(entry);
    await tick();
    document.getElementById('override-heading')?.focus();
  }

  // A message naming the field, shown in place of sending the form.
  class Refused extends Error {}

  function number(s: string, refusal: string): number {
    const t = s.trim();
    if (t === '' || !Number.isFinite(Number(t))) throw new Refused(refusal);
    return Number(t);
  }

  function onOff(key: OnOff, label: string, s: string): unknown {
    if (kinds[key] === 'boolean') return s === 'true';
    if (kinds[key] === 'number')
      return s.trim() === '' ? null : number(s, `${label}: not a number.`);
    return s === '' ? null : s;
  }

  function list(): unknown[] | null {
    if (!entries.length) return null;
    return entries.map((e, i) =>
      e.kind === 'number' ? number(e.text, `Values: value ${i + 1} is not a number.`) : e.text,
    );
  }

  function value(key: PropertyField, label: string, s: string): unknown {
    if (key === 'value_on' || key === 'value_off') return onOff(key, label, s);
    if (key === 'values') return list();
    const t = s.trim();
    if (key === 'type') return t;
    if (key === 'settable') return t === 'true';
    if (t === '') return null;
    // Text that is not a finite number goes as typed, for the server's 422 to name the field.
    if (NUMBERS.has(key)) return Number.isFinite(Number(t)) ? Number(t) : t;
    return t;
  }

  function kindChanged(key: OnOff): void {
    if (kinds[key] === 'boolean' && text[key] !== 'true' && text[key] !== 'false')
      text[key] = 'true';
  }

  async function add(): Promise<void> {
    const e = entry('');
    entries.push(e);
    await tick();
    entryInputs[e.id]!.focus();
  }

  async function remove(i: number): Promise<void> {
    entries.splice(i, 1);
    await tick();
    addButton!.focus();
  }

  const url = (p: string) =>
    `/devices/${encodeURIComponent(device.id)}/properties/${encodeURIComponent(p)}/override`;

  async function close(prop: string): Promise<void> {
    editing = null;
    await tick();
    editButtons[prop]!.focus();
  }

  async function save(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const p = editedProp!;
    error = null;
    let body: Record<string, unknown>;
    try {
      body = Object.fromEntries(
        FIELDS.filter((f) => overridden[f.key]).map((f) => [
          f.key,
          value(f.key, f.label, text[f.key] ?? ''),
        ]),
      );
    } catch (err) {
      if (!(err instanceof Refused)) throw err;
      error = err.message;
      return;
    }
    busy = true;
    try {
      await send('PUT', url(p.property), body);
      status = `Saved the override of ${name(p)}.`;
      await close(p.property);
    } catch (err) {
      error = err instanceof ApiError ? err.detail : String(err);
    } finally {
      busy = false;
    }
  }

  async function clear(): Promise<void> {
    const p = editedProp!;
    busy = true;
    error = null;
    try {
      await send('DELETE', url(p.property));
      status = `Cleared the override of ${name(p)}.`;
      await close(p.property);
    } catch (err) {
      error = err instanceof ApiError ? err.detail : String(err);
    } finally {
      busy = false;
    }
  }
</script>

<section aria-labelledby="props">
  <h2 id="props">Properties</h2>
  <div class="card">
    <!-- The table is wider than a phone: it scrolls inside its card. A scrolling region
         takes focus so the keyboard can scroll it (WCAG 2.1.1). -->
    <!-- svelte-ignore a11y_no_noninteractive_tabindex -->
    <div class="scroll" role="region" aria-label="Property table" tabindex="0">
      <table>
        <thead>
          <tr>
            <th scope="col">Property</th>
            <th scope="col">Type</th>
            <th scope="col">Unit</th>
            <th scope="col">Range or values</th>
            <th scope="col">Settable</th>
            <th scope="col">Layer</th>
            {#if canEdit}<th scope="col"><span class="sr-only">Actions</span></th>{/if}
          </tr>
        </thead>
        <tbody>
          {#each device.properties as p (p.property)}
            <tr>
              <th scope="row">{name(p)}</th>
              <td>{p.type}</td>
              <td>{p.unit ?? '—'}</td>
              <td>{range(p)}</td>
              <td>{p.writable ? 'Yes' : 'No'}</td>
              <td>{layer(p)}</td>
              {#if canEdit}
                <td>
                  {#if !p.derived}
                    <button
                      bind:this={editButtons[p.property]}
                      onclick={() => edit(p)}
                      aria-label={`Edit ${name(p)}`}
                      aria-expanded={editing === p.property}
                    >
                      Edit
                    </button>
                  {/if}
                </td>
              {/if}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <p class="small" role="status">{status}</p>

    {#if editedProp && canEdit}
      {@const p = editedProp}
      {#key `${device.id}|${p.property}`}
        <form onsubmit={save} aria-labelledby="override-heading">
          <h3 id="override-heading" tabindex="-1">Override {name(p)}</h3>
          {#each FIELDS as f (f.key)}
            {@const from = shown(inherited(p, f.key))}
            <fieldset class="row">
              <legend>{f.label}</legend>
              <label>
                <input type="checkbox" bind:checked={overridden[f.key]} />
                Override
              </label>
              {#if overridden[f.key]}
                {#if f.key === 'type'}
                  <select aria-label={f.label} bind:value={text[f.key]}>
                    {#each TYPES as t (t)}<option value={t}>{t}</option>{/each}
                  </select>
                {:else if f.key === 'category'}
                  <select aria-label={f.label} bind:value={text[f.key]}>
                    <option value="">None</option>
                    <option value="config">Config</option>
                    <option value="diagnostic">Diagnostic</option>
                  </select>
                {:else if f.key === 'value_on' || f.key === 'value_off'}
                  {@const key = f.key}
                  <select
                    aria-label={`${f.label} type`}
                    bind:value={kinds[key]}
                    onchange={() => kindChanged(key)}
                  >
                    <option value="text">Text</option>
                    <option value="number">Number</option>
                    <option value="boolean">True/false</option>
                  </select>
                  {#if kinds[key] === 'boolean'}
                    <select aria-label={f.label} bind:value={text[key]}>
                      <option value="true">true</option>
                      <option value="false">false</option>
                    </select>
                  {:else}
                    <input
                      aria-label={f.label}
                      aria-describedby={`hint-${key}`}
                      bind:value={text[key]}
                      inputmode={kinds[key] === 'number' ? 'decimal' : undefined}
                    />
                    <span id={`hint-${key}`} class="small muted">Empty means none.</span>
                  {/if}
                {:else if f.key === 'values'}
                  <ul class="entries">
                    {#each entries as e, i (e.id)}
                      <li class="row">
                        <input
                          aria-label={`Value ${i + 1}`}
                          bind:value={e.text}
                          bind:this={entryInputs[e.id]}
                          inputmode={e.kind === 'number' ? 'decimal' : undefined}
                        />
                        <select aria-label={`Value ${i + 1} type`} bind:value={e.kind}>
                          <option value="text">Text</option>
                          <option value="number">Number</option>
                        </select>
                        <button
                          type="button"
                          aria-label={`Remove value ${i + 1}`}
                          onclick={() => remove(i)}
                        >
                          Remove
                        </button>
                      </li>
                    {:else}
                      <li class="small muted">No values.</li>
                    {/each}
                  </ul>
                  <button type="button" bind:this={addButton} onclick={add}>Add value</button>
                {:else if f.key === 'settable'}
                  <select aria-label={f.label} bind:value={text[f.key]}>
                    <option value="true">Yes</option>
                    <option value="false">No</option>
                  </select>
                {:else}
                  <input
                    aria-label={f.label}
                    aria-describedby={f.nullable ? `hint-${f.key}` : undefined}
                    bind:value={text[f.key]}
                    inputmode={NUMBERS.has(f.key) ? 'decimal' : undefined}
                  />
                  {#if f.nullable}
                    <span id={`hint-${f.key}`} class="small muted">Empty means none.</span>
                  {/if}
                {/if}
              {:else}
                <span class="small muted">
                  From {LAYER[p.source]}{from ? `: ${from}` : ''}
                </span>
              {/if}
            </fieldset>
          {/each}
          {#if error}<p class="error" role="alert">{error}</p>{/if}
          <p class="row">
            <button type="submit" disabled={busy}>Save</button>
            {#if p.override}
              <button type="button" disabled={busy} onclick={clear}>Clear override</button>
            {/if}
            <button type="button" disabled={busy} onclick={() => close(p.property)}>Cancel</button>
          </p>
        </form>
      {/key}
    {/if}
  </div>
</section>

<style>
  /* Positioned, so the Actions header's sr-only text is clipped with the table rather than
     widening the page. */
  .scroll {
    position: relative;
    overflow-x: auto;
  }
  /* Whole words: a narrow screen scrolls the table rather than breaking them mid-letter. */
  .scroll table {
    overflow-wrap: normal;
  }
  .entries {
    list-style: none;
    padding: 0;
    margin: 0;
  }
</style>
