<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick, untrack } from 'svelte';
  import { DESIGNATION_TYPES } from '../designations/registry';
  import { send } from '../lib/api';
  import { refusal } from '../lib/deviceSettings';
  import { cardEligible, label, primaryProperties } from '../lib/format';
  import { router } from '../lib/router.svelte';
  import { app } from '../lib/state.svelte';
  import type { Designation, Device } from '../lib/types';
  import Confirm from './Confirm.svelte';

  let {
    device,
    onhidden,
  }: {
    device: Device;
    /** Called with the device's label after hiding it, in place of going home. */
    onhidden?: (label: string) => void;
  } = $props();

  const base = $derived(`/devices/${encodeURIComponent(device.id)}`);

  let busy = $state(false);
  let status = $state('');
  let hideError = $state<string | null>(null);
  let labelError = $state<string | null>(null);
  let staleError = $state<string | null>(null);
  let designationError = $state<string | null>(null);
  let cardError = $state<string | null>(null);
  let hideConfirm = $state<Confirm>();

  // Every reload of the device list replaces `device`. The stale-after and designation fields
  // follow it through a string, which only changes when the stored value does, so a reload that
  // keeps the stored value leaves an edit in progress, and one that changes it resets the field.
  const storedLabel = $derived(device.stored_label ?? '');
  let labelText = $derived(storedLabel);
  const storedStale = $derived(device.stale_after ?? '');
  let stale = $derived(storedStale);
  // The types that apply to the device, and a stored designation's own type so it can be removed.
  const types = $derived(
    Object.values(DESIGNATION_TYPES).filter(
      (t) => t.applies(device) || t.kind === device.designation?.kind,
    ),
  );
  // The kind list: each type, then each kinded type once per device kind, by the kind's name
  // (docs/specs/designation-kinds.md, Behavior 13). A stored kind no longer listed shows its id.
  const optionOf = (d: Designation) => (d.device_kind ? `${d.kind}:${d.device_kind}` : d.kind);
  const options = $derived.by(() => {
    const plain = types
      .filter((t) => !t.kinded)
      .map((t) => ({ value: t.kind, label: t.label, type: t, deviceKind: undefined }));
    const kinded = types
      .filter((t) => t.kinded)
      .flatMap((t) => {
        // In the server's order, by name; a stored kind no longer listed comes last.
        const kinds = app.kinds.map((k) => ({ id: k.id, name: k.name }));
        const held = device.designation?.kind === t.kind ? device.designation.device_kind : null;
        if (held && !kinds.some((k) => k.id === held)) kinds.push({ id: held, name: held });
        return kinds.map((k) => ({
          value: `${t.kind}:${k.id}`,
          label: k.name,
          type: t,
          deviceKind: k.id,
        }));
      });
    return [...plain, ...kinded];
  });
  // A device a kinded type applies to, while it is offered no option.
  const wantsKind = $derived(!options.length && types.some((t) => t.kinded && t.applies(device)));
  // The designation fields' string holds the stored designation and the first option's empty
  // value for the device.
  const stored = $derived(
    options.length
      ? JSON.stringify({ d: device.designation, empty: options[0]!.type.empty(device) })
      : 'null',
  );
  const held = $derived(JSON.parse(stored) as { d: Designation | null; empty: unknown } | null);
  // The option picked in the editor, else the stored one, else the first offered when the stored
  // designation last changed; each kept until the stored designation changes, or until its option
  // goes (a kind removed meanwhile), when the editor shows the first option.
  let pick = $state<{ stored: string; value: string } | null>(null);
  const first = $derived.by(() => {
    void stored;
    return untrack(() => options[0]?.value ?? '');
  });
  const choice = $derived.by(() => {
    const want = pick && pick.stored === stored ? pick.value : held?.d ? optionOf(held.d) : first;
    return options.some((o) => o.value === want) ? want : (options[0]?.value ?? '');
  });
  const option = $derived(options.find((o) => o.value === choice));
  const type = $derived(option?.type);
  // A string, so another kind of the same type keeps the fields as typed.
  const typeKind = $derived(type?.kind ?? '');
  let working = $derived.by(() => {
    const k = typeKind;
    const d = held?.d;
    const w = $state(
      d?.kind === k
        ? DESIGNATION_TYPES[k]!.edit(d)
        : k === untrack(() => options[0]?.type.kind)
          ? held?.empty
          : untrack(() => DESIGNATION_TYPES[k]?.empty(device)),
    );
    return w;
  });

  // The card's choice follows the stored list through a string, as the fields above do.
  const storedCard = $derived(JSON.stringify(device.card_properties));
  const SLOTS = [0, 1, 2, 3];
  const padded = (names: string[]) => SLOTS.map((i) => names[i] ?? '');
  let cardMode = $derived(storedCard === 'null' ? 'auto' : 'choose');
  let picks = $derived.by(() => {
    const w = $state(padded((JSON.parse(storedCard) as string[] | null) ?? []));
    return w;
  });
  const choices = $derived.by(() => {
    const eligible = device.properties.filter(cardEligible);
    const named = eligible.map((p) => ({ value: p.property, text: label(p, p.property) }));
    const shared = (t: string) => named.filter((o) => o.text === t).length > 1;
    return named
      .map((o) => (shared(o.text) ? { ...o, text: `${o.text} (${o.value})` } : o))
      .sort((a, b) => a.text.localeCompare(b.text) || a.value.localeCompare(b.value));
  });

  /** "Choose" from the automatic choice starts at the readings the card shows now. */
  function startChoosing(): void {
    if (storedCard !== 'null') return;
    const w = $state(
      padded(
        primaryProperties(device)
          .slice(0, 4)
          .map((p) => p.property),
      ),
    );
    picks = w;
  }

  /** An option of another type starts from that type's empty value (`working`). */
  function pickKind(e: Event): void {
    pick = { stored, value: (e.currentTarget as HTMLSelectElement).value };
  }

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
    if (onhidden) {
      onhidden(name);
      return;
    }
    router.go('/');
    app.notice = { path: '/', text: `${name} is hidden. Unhide it from Devices.` };
    await tick();
    document.getElementById('content')?.focus();
  }

  async function saveLabel(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const value = labelText.trim() || null;
    await run(
      () => send('PATCH', `${base}/settings`, { label: value }),
      'Label saved.',
      (m) => (labelError = m),
    );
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

  async function saveDesignation(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    await run(
      () => {
        const written = type!.write(working) as Record<string, unknown>;
        const designation = option!.deviceKind
          ? { ...written, device_kind: option!.deviceKind }
          : written;
        return send('PATCH', `${base}/settings`, { designation });
      },
      'Designation saved.',
      (m) => (designationError = m),
    );
  }

  async function saveCard(e: SubmitEvent): Promise<void> {
    e.preventDefault();
    const names = picks.filter(Boolean);
    let value: string[] | null = null;
    if (cardMode === 'choose') {
      cardError = null;
      if (!names.length) {
        cardError = 'Choose at least one reading, or Automatic.';
        return;
      }
      if (new Set(names).size !== names.length) {
        cardError = 'Each reading can be chosen once.';
        return;
      }
      value = names;
    }
    await run(
      () => send('PATCH', `${base}/settings`, { card_properties: value }),
      'Card saved.',
      (m) => (cardError = m),
    );
  }

  async function removeDesignation(): Promise<void> {
    await run(
      () => send('PATCH', `${base}/settings`, { designation: null }),
      'Designation removed.',
      (m) => (designationError = m),
    );
  }
</script>

<div class="settings">
  <h3>Settings</h3>
  <p>
    <button disabled={busy} onclick={() => hideConfirm?.open()}>Hide device</button>
  </p>
  {#if hideError}<div class="banner crit" role="alert">{hideError}</div>{/if}

  <form class="grid-form" onsubmit={saveLabel}>
    <label for="device-label">Label</label>
    <input
      id="device-label"
      bind:value={labelText}
      autocomplete="off"
      placeholder={device.friendly_name}
      aria-describedby="device-label-hint{labelError ? ' label-error' : ''}"
    />
    <span id="device-label-hint" class="small muted">
      Blank shows its friendly name, {device.friendly_name}.
    </span>
    <button type="submit" disabled={busy}>Save label</button>
  </form>
  {#if labelError}<div id="label-error" class="banner crit" role="alert">{labelError}</div>{/if}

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

  {#if type}
    <form class="grid-form" onsubmit={saveDesignation} aria-labelledby="designation-heading">
      <h4 id="designation-heading">Designation</h4>
      <p class="small muted">{type.hint}</p>
      <label for="designation-kind">Designation kind</label>
      <select id="designation-kind" value={choice} onchange={pickKind}>
        {#each options as o (o.value)}
          <option value={o.value}>{o.label}</option>
        {/each}
      </select>
      <type.Fields
        {device}
        bind:working
        describedby={designationError ? 'designation-error' : undefined}
      />
      <span class="row">
        <button type="submit" disabled={busy}>Save designation</button>
        {#if device.designation}
          <button type="button" disabled={busy} onclick={removeDesignation}>
            Remove designation
          </button>
        {/if}
      </span>
    </form>
    {#if designationError}<div id="designation-error" class="banner crit" role="alert">
        {designationError}
      </div>{/if}
  {:else if wantsKind}
    <h4>Designation</h4>
    <p class="small muted">Add a device kind on the Admin page to give this device one.</p>
  {/if}

  <form class="grid-form" onsubmit={saveCard}>
    <fieldset aria-describedby={cardError ? 'card-error' : undefined}>
      <legend>Card</legend>
      <p class="small muted">The readings this device's card shows on the dashboard.</p>
      <label class="row">
        <input type="radio" name="card-mode" value="auto" bind:group={cardMode} />Automatic
      </label>
      <label class="row">
        <input
          type="radio"
          name="card-mode"
          value="choose"
          bind:group={cardMode}
          onchange={startChoosing}
        />Choose
      </label>
      {#if cardMode === 'choose'}
        {#each SLOTS as i (i)}
          <label for="card-reading-{i}">Reading {i + 1}</label>
          <select id="card-reading-{i}" bind:value={picks[i]}>
            <option value="">None</option>
            {#if picks[i] && !choices.some((o) => o.value === picks[i])}
              <option value={picks[i]}>{picks[i]} (not available now)</option>
            {/if}
            {#each choices as o (o.value)}
              <option value={o.value}>{o.text}</option>
            {/each}
          </select>
        {/each}
      {/if}
      {#if cardError}<div id="card-error" class="banner crit" role="alert">{cardError}</div>{/if}
      <button type="submit" disabled={busy}>Save card</button>
    </fieldset>
  </form>
  <p class="small" role="status">{status}</p>

  <Confirm
    bind:this={hideConfirm}
    id="hide-device"
    title="Hide {device.label}?"
    action="Hide"
    onconfirm={hide}
  >
    <p>It leaves the dashboard and raises no alerts while hidden. Unhide it from Devices.</p>
  </Confirm>
</div>

<style>
  .grid-form {
    display: grid;
    gap: 6px;
    max-width: 28rem;
    margin-bottom: 12px;
  }
  fieldset {
    display: grid;
    gap: 6px;
    border: 0;
    padding: 0;
    margin: 0;
  }
  legend {
    font-weight: 600;
    padding: 0;
    margin-bottom: 6px;
  }
</style>
