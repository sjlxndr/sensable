<!-- SPDX-License-Identifier: Apache-2.0 -->
<script lang="ts">
  import type { DesignationFieldsProps } from '../../kind';
  import type { ThresholdWorking } from '../../threshold';
  import ThresholdFields from '../../ThresholdFields.svelte';
  import { storedProperties } from './running';

  let {
    device,
    working = $bindable(),
    describedby,
  }: DesignationFieldsProps<ThresholdWorking> = $props();
</script>

<ThresholdFields
  bind:working
  choices={storedProperties(device)}
  nameLabel="Name"
  propertyLabel="Property"
  {describedby}
/>
