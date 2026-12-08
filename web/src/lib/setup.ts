// SPDX-License-Identifier: Apache-2.0
import type { Device } from './types';

/**
 * Why a device in the device list is not yet set up, as text; empty when it is set up
 * (docs/specs/device-adoption.md, "Which devices are not yet set up").
 */
export function setupReasons(d: Device, locationsManaged: boolean): string[] {
  if (!d.in_catalog) return [];
  const reasons: string[] = [];
  // A device ID is <network>:<address> (docs/specs/transports.md).
  if (d.friendly_name === d.id.slice(d.id.indexOf(':') + 1)) reasons.push('Named by its address');
  if (locationsManaged && d.location === null) reasons.push('No location');
  return reasons;
}
