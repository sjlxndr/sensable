// SPDX-License-Identifier: Apache-2.0
// The devices and properties a chart can draw from (docs/specs/chart-panel.md).
import type { Device, Property } from '../../../lib/types';

/** Properties a chart line can draw: numeric only. */
export function lineProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric');
}

const byLabel = (a: Device, b: Device) => a.label.localeCompare(b.label);

/** Devices a chart line can draw from: listed devices with a numeric property. */
export function lineDevices(all: Device[]): Device[] {
  return all.filter((d) => d.in_catalog && lineProperties(d).length).sort(byLabel);
}

/** Devices a chart can shade: listed devices that carry a designation. */
export function shadeDevices(all: Device[]): Device[] {
  return all.filter((d) => d.in_catalog && d.designation).sort(byLabel);
}
