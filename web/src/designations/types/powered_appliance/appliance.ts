// SPDX-License-Identifier: Apache-2.0
// Editing and describing a powered-appliance designation (docs/specs/chart-panel.md).
import { formatValue, label, type TempUnit } from '../../../lib/format';
import type { Device, Property } from '../../../lib/types';
import type { ApplianceWorking, PoweredAppliance } from './types';

/** Properties a designation can follow: numeric or binary. */
/** A device that supplies power: Zigbee2MQTT exposes a switch for it. */
export function applies(d: Device): boolean {
  return d.properties.some((p) => p.group === 'switch');
}

export function designationProperties(d: Device): Property[] {
  return d.properties.filter((p) => p.type === 'numeric' || p.type === 'binary');
}

export function empty(device: Device): ApplianceWorking {
  return { name: '', property: designationProperties(device)[0]?.property ?? '', above: 0 };
}

export function edit(d: PoweredAppliance): ApplianceWorking {
  return { name: d.name, property: d.property, above: d.above };
}

export function write(w: ApplianceWorking): unknown {
  return { kind: 'powered_appliance', name: w.name, property: w.property, above: w.above };
}

/** The device page's row: what the appliance is called and when it counts as running. */
export function describe(device: Device, d: PoweredAppliance, temp: TempUnit): string {
  const p = device.properties.find((x) => x.property === d.property);
  return (
    `${d.name}, running while ${label(p, d.property).toLowerCase()} is above ` +
    formatValue(p, d.above, temp)
  );
}
