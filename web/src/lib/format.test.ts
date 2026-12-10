// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { dateTime, historyCharts, primaryProperties } from './format';
import type { Device, Property } from './types';

function prop(property: string, extra: Partial<Property> = {}): Property {
  return {
    property,
    source: 'self-description',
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

// docs/specs/user-prefs.md, rule 7
describe('dateTime', () => {
  const at = '2026-01-01T15:05:00Z';

  test('uses 24-hour time when the user picked it, in a 12-hour locale', () => {
    const s = dateTime(at, 'UTC', '24h', 'en-US');
    expect(s).toContain('15:05');
    expect(s).not.toMatch(/PM/i);
  });

  test('uses 12-hour time when the user picked it, in a 24-hour locale', () => {
    const s = dateTime(at, 'UTC', '12h', 'en-GB');
    expect(s).toContain('3:05');
    expect(s).toMatch(/pm/i);
  });

  test("follows the locale's clock when the user picked none", () => {
    expect(dateTime(at, 'UTC', null, 'en-US')).toMatch(/3:05\sPM/);
    expect(dateTime(at, 'UTC', null, 'en-GB')).toContain('15:05');
  });
});
