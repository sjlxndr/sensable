// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { ApiError } from './api';
import {
  compareDevices,
  compareProperties,
  panelDevices,
  panelProperties,
  propertyText,
  refusal,
} from './deviceSettings';
import type { Device, Property } from './types';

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

const dev = (id: string, label: string, properties: Property[], in_catalog = true): Device => ({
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
});

const plug = dev('plug', 'Plug', [
  prop('state', 'binary'),
  prop('power', 'numeric', 'W'),
  prop('power_on_behavior', 'enum'),
]);

describe('panelProperties', () => {
  test('keeps numeric and binary properties only', () => {
    expect(panelProperties(plug).map((p) => p.property)).toEqual(['state', 'power']);
  });
});

describe('compareProperties', () => {
  test('keeps numeric properties only', () => {
    expect(compareProperties(plug).map((p) => p.property)).toEqual(['power']);
  });
});

describe('panelDevices', () => {
  test('lists listed devices with a numeric or binary property, by label', () => {
    const sw = dev('sw', 'Switch', [prop('state', 'binary')]);
    const gone = dev('gone', 'Gone', [prop('power', 'numeric')], false);
    const text = dev('text', 'Text', [prop('action', 'enum')]);
    expect(panelDevices([sw, plug, gone, text]).map((d) => d.id)).toEqual(['plug', 'sw']);
  });
});

describe('compareDevices', () => {
  const th = dev('th', 'Outdoor', [prop('temperature', 'numeric', '°C')]);
  const sw = dev('sw', 'Switch', [prop('state', 'binary')]);
  const gone = dev('gone', 'Gone', [prop('temperature', 'numeric')], false);
  const bench = dev('bench', 'Bench', [prop('humidity', 'numeric', '%')]);

  test('lists other listed devices with a numeric property, by label', () => {
    expect(compareDevices([plug, th, sw, gone, bench], 'plug').map((d) => d.id)).toEqual([
      'bench',
      'th',
    ]);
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
