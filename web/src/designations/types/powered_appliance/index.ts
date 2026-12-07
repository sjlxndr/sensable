// SPDX-License-Identifier: Apache-2.0
// The powered-appliance designation type (docs/specs/chart-panel.md).
import { defineDesignationType } from '../../kind';
import { applies, describe, edit, empty, write } from './appliance';
import Fields from './Fields.svelte';
import type { ApplianceWorking, PoweredAppliance } from './types';

export default defineDesignationType<PoweredAppliance, ApplianceWorking>({
  kind: 'powered_appliance',
  label: 'Powered appliance',
  term: 'Appliance',
  hint: 'What this device powers, named on charts that shade its running periods.',
  applies,
  Fields,
  empty,
  edit,
  write,
  describe,
});
