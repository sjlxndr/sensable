<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { DesignationFieldsProps } from '../../kind';
  import ThresholdFields from '../../ThresholdFields.svelte';
  import { designationProperties } from './appliance';
  import type { ApplianceWorking } from './types';

  let {
    device,
    working = $bindable(),
    describedby,
  }: DesignationFieldsProps<ApplianceWorking> = $props();
</script>

<ThresholdFields
  bind:working
  choices={designationProperties(device)}
  nameLabel="Appliance name"
  propertyLabel="Appliance property"
  {describedby}
/>
