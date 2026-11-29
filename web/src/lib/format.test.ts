// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { historyCharts, primaryProperties } from './format';
import type { Device, Property } from './types';

function prop(property: string, extra: Partial<Property> = {}): Property {
  return {
    property,
    type: 'numeric',
    name: property,
    access: 1,
    writable: false,
    diagnostic: false,
    derived: false,
    ...extra,
  };
}

const TEMP = prop('temperature', { unit: '°C' });
const HUM = prop('humidity', { unit: '%' });
const DP = prop('dew_point', { unit: '°C', derived: true });
const AH = prop('absolute_humidity', { unit: 'g/m³', derived: true });
const keys = (cs: { properties: Property[] }[]) =>
  cs.map((c) => c.properties.map((p) => p.property));

// docs/specs/derived-humidity.md, Device page
describe('historyCharts', () => {
  test('puts both derived properties in one chart after humidity, dew point first', () => {
    expect(keys(historyCharts([TEMP, HUM, DP, AH, prop('battery')]))).toEqual([
      ['temperature'],
      ['humidity'],
      ['dew_point', 'absolute_humidity'],
      ['battery'],
    ]);
  });

  test('a single derived property is an ordinary chart', () => {
    const own = prop('dew_point', { unit: '°C' });
    expect(keys(historyCharts([TEMP, HUM, own, AH]))).toEqual([
      ['temperature'],
      ['humidity'],
      ['dew_point'],
      ['absolute_humidity'],
    ]);
  });

  test('properties without derived ones each get a chart', () => {
    expect(keys(historyCharts([TEMP, HUM]))).toEqual([['temperature'], ['humidity']]);
  });

  test('each chart has a stable key', () => {
    expect(historyCharts([TEMP, HUM, DP, AH]).map((c) => c.key)).toEqual([
      'temperature',
      'humidity',
      'dew_point',
    ]);
  });
});

describe('primaryProperties', () => {
  test('leaves out derived properties', () => {
    const d = {
      properties: [TEMP, HUM, DP, AH],
      state: { temperature: 20, humidity: 50, dew_point: 9.26, absolute_humidity: 8.62 },
    } as unknown as Device;
    expect(primaryProperties(d).map((p) => p.property)).toEqual(['temperature', 'humidity']);
  });
});
