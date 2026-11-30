// SPDX-License-Identifier: Apache-2.0
// The powered-appliance designation (docs/specs/chart-panel.md); mirrors the API schemas in
// docs/api/openapi.json.
import type { Designation } from '../../../lib/types';

export interface PoweredAppliance extends Designation {
  kind: 'powered_appliance';
  /** A numeric or binary property the device reports. */
  property: string;
  /** Running while the latest reading of `property` is above this, in its stored unit. */
  above: number;
}

/** The editor's working value; `above` is null while its field is empty. */
export interface ApplianceWorking {
  name: string;
  property: string;
  above: number | null;
}
