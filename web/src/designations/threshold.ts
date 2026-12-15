// SPDX-License-Identifier: Apache-2.0
// What the designation types that run above a threshold share (docs/specs/designation-kinds.md,
// Behavior 1): their working value and their row text.
import { formatValue, label, type TempUnit } from '../lib/format';
import type { Device } from '../lib/types';

/** The editor's working value; `above` is null while its field is empty. */
export interface ThresholdWorking {
  name: string;
  property: string;
  above: number | null;
}

/** The device page's row: what the device is called and when it counts as running. */
export function describeThreshold(
  device: Device,
  d: { name: string; property: string; above: number },
  temp: TempUnit,
): string {
  const p = device.properties.find((x) => x.property === d.property);
  return (
    `${d.name}, running while ${label(p, d.property).toLowerCase()} is above ` +
    formatValue(p, d.above, temp)
  );
}
