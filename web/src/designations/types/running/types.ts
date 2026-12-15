// SPDX-License-Identifier: Apache-2.0
// The running designation (docs/specs/designation-kinds.md); mirrors the API schemas in
// docs/api/openapi.json.
import type { Designation } from '../../../lib/types';

export interface RunningDesignation extends Designation {
  kind: 'running';
  /** The device kind's id; core reads and writes it. */
  device_kind: string;
  /** A stored numeric or binary property the device reports. */
  property: string;
  /** Running while the latest reading of `property` is above this, in its stored unit. */
  above: number;
}
