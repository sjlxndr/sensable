<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import { propertyText } from '../../../lib/deviceSettings';
  import type { DesignationFieldsProps } from '../../kind';
  import { designationProperties } from './appliance';
  import type { ApplianceWorking } from './types';

  let {
    device,
    working = $bindable(),
    describedby,
  }: DesignationFieldsProps<ApplianceWorking> = $props();

  const choices = $derived(designationProperties(device));
  const unit = $derived(choices.find((p) => p.property === working.property)?.unit);
  const binary = $derived(choices.find((p) => p.property === working.property)?.type === 'binary');
</script>

<label for="designation-name">Appliance name</label>
<input
  id="designation-name"
  bind:value={working.name}
  maxlength="60"
  autocomplete="off"
  aria-describedby={describedby}
/>
<label for="designation-property">Appliance property</label>
<select id="designation-property" bind:value={working.property}>
  {#each choices as p (p.property)}
    <option value={p.property}>{propertyText(p)}</option>
  {/each}
</select>
<label for="designation-above">
  Running above{#if unit}&nbsp;({unit}){/if}
</label>
<input
  id="designation-above"
  type="number"
  step="any"
  bind:value={working.above}
  aria-describedby={binary ? 'designation-above-hint' : undefined}
/>
{#if binary}
  <span id="designation-above-hint" class="small muted">On is 1 and off is 0.</span>
{/if}
