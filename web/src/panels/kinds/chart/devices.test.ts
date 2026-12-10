// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import type { Designation, Device, Property } from '../../../lib/types';
import { lineDevices, lineProperties, shadeDevices } from './devices';

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  unit,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
});

const dev = (
  id: string,
  label: string,
  properties: Property[],
  in_catalog = true,
  designation: Designation | null = null,
): Device => ({
  id,
  transport: 'probe',
  friendly_name: id,
  label,
  location: null,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog,
  availability: null,
  last_seen: null,
  properties,
  state: {},
  stale_after: null,
  designation,
  card_properties: null,
  stored_label: null,
  firmware: null,
});

const plug = dev('plug', 'Plug', [
  prop('state', 'binary'),
  prop('power', 'numeric', 'W'),
  prop('power_on_behavior', 'enum'),
]);

describe('lineProperties', () => {
  test('keeps numeric properties only', () => {
    expect(lineProperties(plug).map((p) => p.property)).toEqual(['power']);
  });
});

describe('lineDevices', () => {
  test('lists listed devices with a numeric property, by label', () => {
    const th = dev('th', 'Outdoor', [prop('temperature', 'numeric', '°C')]);
    const sw = dev('sw', 'Switch', [prop('state', 'binary')]);
    const gone = dev('gone', 'Gone', [prop('temperature', 'numeric')], false);
    const bench = dev('bench', 'Bench', [prop('humidity', 'numeric', '%')]);
    expect(lineDevices([plug, th, sw, gone, bench]).map((d) => d.id)).toEqual([
      'bench',
      'th',
      'plug',
    ]);
  });
});

describe('shadeDevices', () => {
  test('lists listed devices that carry a designation, by label', () => {
    // The chart reads only a designation's name, whatever its type.
    const heater: Designation = { kind: 'probe_type', name: 'Heater' };
    const a = dev('a', 'Outlet B', [prop('power', 'numeric', 'W')], true, heater);
    const b = dev('b', 'Outlet A', [prop('power', 'numeric', 'W')], true, heater);
    const gone = dev('gone', 'Gone', [prop('power', 'numeric', 'W')], false, heater);
    expect(shadeDevices([plug, a, gone, b]).map((d) => d.id)).toEqual(['b', 'a']);
  });
});
