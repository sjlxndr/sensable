// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The running designation type (docs/specs/designation-kinds.md, Behaviors 2 to 5).
import { render, screen } from '@testing-library/svelte';
import { describe, expect, test } from 'vitest';
import type { Device, Property } from '../../../lib/types';
import running from './index';
import type { RunningDesignation } from './types';

const prop = (
  property: string,
  type: Property['type'],
  over: Partial<Property> = {},
): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
  ...over,
});

const dev = (properties: Property[]): Device => ({
  id: 'd',
  transport: 'probe',
  friendly_name: 'd',
  label: 'd',
  location: null,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog: true,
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

const bulb = dev([
  prop('linkquality', 'numeric', { diagnostic: true }),
  prop('brightness', 'numeric'),
  prop('state', 'binary'),
]);
const sensor = dev([
  prop('battery', 'numeric', { diagnostic: true, unit: '%' }),
  prop('temperature', 'numeric', { unit: '°C', label: 'Temperature' }),
  prop('dew_point', 'numeric', { derived: true, source: 'derived', unit: '°C' }),
]);
const derivedOnly = dev([prop('dew_point', 'numeric', { derived: true, source: 'derived' })]);
const textOnly = dev([prop('note', 'text')]);

test('is kinded', () => {
  expect(running.kind).toBe('running');
  expect(running.kinded).toBe(true);
  expect(running.label).toBe('Kind');
  expect(running.term).toBe('Kind');
});

// Behavior 3; the server's test_applies uses the same shapes.
describe('applies', () => {
  test('to a device with a stored numeric or binary property', () => {
    expect(running.applies(bulb)).toBe(true);
    expect(running.applies(sensor)).toBe(true);
  });

  test('not to a device with only derived or text properties', () => {
    expect(running.applies(derivedOnly)).toBe(false);
    expect(running.applies(textOnly)).toBe(false);
  });
});

// Behavior 4.
describe('the working value for a device without a designation', () => {
  test('follows the first non-diagnostic binary property', () => {
    expect(running.empty(bulb)).toEqual({ name: '', property: 'state', above: 0 });
  });

  test('else the first non-diagnostic numeric one, never a derived one', () => {
    expect(running.empty(sensor)).toEqual({ name: '', property: 'temperature', above: 0 });
  });

  test('else the first choice', () => {
    const diag = dev([prop('linkquality', 'numeric', { diagnostic: true })]);
    expect(running.empty(diag)).toEqual({ name: '', property: 'linkquality', above: 0 });
  });
});

test('writes the designation without device_kind, which core adds', () => {
  expect(running.write({ name: 'Grow light', property: 'temperature', above: 0 })).toEqual({
    kind: 'running',
    name: 'Grow light',
    property: 'temperature',
    above: 0,
  });
});

test('edits a stored designation', () => {
  const d: RunningDesignation = {
    kind: 'running',
    device_kind: 'light',
    name: 'Porch light',
    property: 'state',
    above: 0,
  };
  expect(running.edit(d)).toEqual({ name: 'Porch light', property: 'state', above: 0 });
});

// Behavior 5: the appliance's row text.
test("describes the designation in the appliance's words", () => {
  const d: RunningDesignation = {
    kind: 'running',
    device_kind: 'light',
    name: 'Grow light',
    property: 'temperature',
    above: 0,
  };
  expect(running.describe(sensor, d, 'celsius')).toBe(
    'Grow light, running while temperature is above 0 °C',
  );
});

describe('the fields', () => {
  test('offer the stored numeric and binary properties under their own labels', () => {
    const working = { name: '', property: 'temperature', above: 0 };
    render(running.Fields, { device: sensor, working });
    expect(screen.getByLabelText('Name')).toBeTruthy();
    const property = screen.getByLabelText('Property') as HTMLSelectElement;
    expect([...property.options].map((o) => o.value)).toEqual(['battery', 'temperature']);
    expect(screen.getByLabelText('Running above (°C)')).toBeTruthy();
  });

  test('hint that on is 1 for a binary property', () => {
    render(running.Fields, { device: bulb, working: { name: '', property: 'state', above: 0 } });
    expect(screen.getByText('On is 1 and off is 0.')).toBeTruthy();
  });
});
