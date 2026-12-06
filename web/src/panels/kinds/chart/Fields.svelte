<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { tick } from 'svelte';
  import { propertyText } from '../../../lib/deviceSettings';
  import { app } from '../../../lib/state.svelte';
  import type { FieldsProps } from '../../kind';
  import { COLOR_NAMES } from './chartPanel';
  import { lineDevices, lineProperties, shadeDevices } from './devices';
  import { newLine, type ChartWorking, type FormLine } from './working';

  let { working = $bindable(), busy }: FieldsProps<ChartWorking> = $props();

  const MAX_LINES = 16;

  const devices = $derived(lineDevices(app.deviceList));
  const appliances = $derived(shadeDevices(app.deviceList));
  const offered = $derived(new Set(appliances.map((d) => d.id)));
  const heldShade = $derived(working.shade.filter((d) => !offered.has(d)));

  let addLineButton = $state<HTMLButtonElement>();

  /** A new device keeps the line's property where it reports it as numeric. */
  function pickDevice(line: FormLine): void {
    const choices = lineProperties(app.devices[line.device]!);
    if (!choices.some((p) => p.property === line.property))
      line.property = choices[0]?.property ?? '';
  }

  async function addLine(): Promise<void> {
    working.lines.push(newLine());
    await tick();
    document.getElementById(`line-${working.lines.length - 1}-device`)?.focus();
  }

  /** Focus goes to the row that took the removed one's place, else to the row above, else Add. */
  async function removeLine(i: number): Promise<void> {
    working.lines.splice(i, 1);
    await tick();
    const row =
      document.getElementById(`line-row-${i}`) ?? document.getElementById(`line-row-${i - 1}`);
    (row?.querySelector<HTMLElement>('select, button') ?? addLineButton)?.focus();
  }

  function toggleShade(device: string, on: boolean): void {
    working.shade = on ? [...working.shade, device] : working.shade.filter((d) => d !== device);
  }

  async function removeShade(device: string): Promise<void> {
    toggleShade(device, false);
    await tick();
    document.getElementById('shade-fieldset')?.querySelector<HTMLElement>('input, button')?.focus();
  }
</script>

<fieldset class="lines">
  <legend>Lines</legend>
  {#each working.lines as line, i (line.key)}
    <div id="line-row-{i}" class="line">
      {#if line.held}
        <span>
          {app.devices[line.device]?.label ?? line.device}
          {line.property}{line.label ? ` "${line.label}"` : ''}
          <span class="small muted">(unavailable)</span>
        </span>
      {:else}
        <label for="line-{i}-device">Line {i + 1} device</label>
        <select id="line-{i}-device" bind:value={line.device} onchange={() => pickDevice(line)}>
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
        <label for="line-{i}-color">Line {i + 1} color</label>
        <span class="color">
          <select id="line-{i}-color" bind:value={line.color}>
            <option value={null}>Automatic</option>
            {#each COLOR_NAMES as name, n (name)}
              <option value={n + 1}>{name}</option>
            {/each}
          </select>
          {#if line.color !== null}
            <span
              class="line-swatch"
              aria-hidden="true"
              style:background="var(--chart-{line.color})"
            ></span>
          {/if}
        </span>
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
      disabled={busy || working.lines.length >= MAX_LINES || !devices.length}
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
        checked={working.shade.includes(d.id)}
        onchange={(e) => toggleShade(d.id, (e.currentTarget as HTMLInputElement).checked)}
      />
      {d.designation?.name} ({d.label})
    </label>
  {/each}
  {#each heldShade as dev (dev)}
    <div class="row">
      <span>{working.names[dev] ?? dev} <span class="small muted">(unavailable)</span></span>
      <button type="button" disabled={busy} onclick={() => removeShade(dev)}>
        Remove shaded {working.names[dev] ?? dev}
      </button>
    </div>
  {/each}
  {#if !appliances.length && !heldShade.length}
    <p class="small muted">
      No device carries a designation. Give one to a plug on its device page.
    </p>
  {/if}
</fieldset>

<style>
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
  .color {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .line-swatch {
    width: 24px;
    height: 24px;
    flex: none;
    border-radius: 3px;
    border: 1px solid var(--border);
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
