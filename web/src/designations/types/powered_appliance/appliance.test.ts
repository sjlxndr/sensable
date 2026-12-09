// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import type { Device, Property } from '../../../lib/types';
import { applies, designationProperties } from './appliance';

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

const dev = (id: string, label: string, properties: Property[], in_catalog = true): Device => ({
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
  designation: null,
  card_properties: null,
  stored_label: null,
  firmware: null,
});

const plug = dev('plug', 'Plug', [
  prop('state', 'binary'),
  prop('power', 'numeric', 'W'),
  prop('power_on_behavior', 'enum'),
]);

describe('designationProperties', () => {
  test('keeps numeric and binary properties only', () => {
    expect(designationProperties(plug).map((p) => p.property)).toEqual(['state', 'power']);
  });
});

// docs/specs/designation-applies.md, acceptance criteria 2 and 4: the same two device shapes
// as the server type's tests.
describe('applies', () => {
  test('to a device with a switch, and not to one without', () => {
    const switched = dev('s', 'Switched', [
      { ...prop('state', 'binary'), group: 'switch' },
      prop('power', 'numeric', 'W'),
    ]);
    const sensor = dev('t', 'Sensor', [prop('temperature', 'numeric', '°C')]);
    expect(applies(switched)).toBe(true);
    expect(applies(sensor)).toBe(false);
  });
});
