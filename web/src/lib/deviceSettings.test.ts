// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { ApiError } from './api';
import {
  designationProperties,
  lineDevices,
  lineProperties,
  propertyText,
  refusal,
  shadeDevices,
} from './deviceSettings';
import type { Designation, Device, Property } from './types';

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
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

describe('designationProperties', () => {
  test('keeps numeric and binary properties only', () => {
    expect(designationProperties(plug).map((p) => p.property)).toEqual(['state', 'power']);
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
    const heater: Designation = {
      kind: 'powered_appliance',
      name: 'Heater',
      property: 'power',
      above: 50,
    };
    const a = dev('a', 'Outlet B', [prop('power', 'numeric', 'W')], true, heater);
    const b = dev('b', 'Outlet A', [prop('power', 'numeric', 'W')], true, heater);
    const gone = dev('gone', 'Gone', [prop('power', 'numeric', 'W')], false, heater);
    expect(shadeDevices([plug, a, gone, b]).map((d) => d.id)).toEqual(['b', 'a']);
  });
});

describe('propertyText', () => {
  test('adds the unit when there is one', () => {
    expect(propertyText(prop('power', 'numeric', 'W'))).toBe('Power (W)');
    expect(propertyText(prop('state', 'binary'))).toBe('State');
  });
});

describe('refusal', () => {
  test('answers the detail of an API refusal', () => {
    expect(refusal(new ApiError(422, 'title must not be empty'))).toBe('title must not be empty');
  });

  test('names the fields of a validation refusal', () => {
    const body = {
      detail: 'request validation failed',
      errors: [{ loc: ['body', 'above'], msg: 'Input should be a valid number' }],
    };
    expect(refusal(new ApiError(422, 'request validation failed', body))).toBe(
      'above: Input should be a valid number',
    );
  });

  test('answers other errors as text', () => {
    expect(refusal(new Error('boom'))).toBe('Error: boom');
  });
});
