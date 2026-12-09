// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The readings a device's card shows (docs/specs/card-properties.md).
import { render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Alert, Device, Property } from '../lib/types';
import DeviceCard from './DeviceCard.svelte';

const prop = (property: string, over: Partial<Property> = {}): Property => ({
  property,
  source: 'self-description',
  type: 'numeric',
  name: property,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
  ...over,
});

const plug = (card: string[] | null): Device => ({
  id: '0xplug',
  transport: 'probe',
  friendly_name: 'greenhouse_plug',
  label: 'Heater outlet',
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
  properties: [
    prop('state', { type: 'binary', access: 7 }),
    prop('power', { unit: 'W' }),
    prop('energy', { unit: 'kWh' }),
    prop('current', { unit: 'A' }),
    prop('voltage', { unit: 'V' }),
    prop('led_brightness', { access: 7, category: 'config' }),
    prop('note', { type: 'text' }),
    prop('identify', { access: 2 }),
  ],
  state: { state: 'ON', power: 52, energy: 3.5, current: 0.2, voltage: 230, note: 'hi' },
  stale_after: null,
  designation: null,
  card_properties: card,
  stored_label: null,
  firmware: null,
});

beforeEach(() => {
  app.alerts = [];
});

const readings = () => [...document.querySelectorAll('dt')].map((d) => d.textContent);
const values = () => [...document.querySelectorAll('dd')].map((d) => d.textContent);

test('null shows the automatic choice', () => {
  render(DeviceCard, { device: plug(null) });
  expect(readings()).toEqual(['State', 'Power', 'Current', 'Energy']);
});

test('a chosen list shows those readings in its order, with a dash for none yet', () => {
  render(DeviceCard, { device: plug(['led_brightness', 'energy']) });
  expect(readings()).toEqual(['Led brightness', 'Energy']);
  expect(values()).toEqual(['—', '3.5 kWh']);
});

test('a chosen reading no longer eligible is left out', () => {
  render(DeviceCard, { device: plug(['gone', 'note', 'identify', 'power']) });
  expect(readings()).toEqual(['Power']);
});

test('a list with nothing eligible shows no readings', () => {
  render(DeviceCard, { device: plug(['gone']) });
  expect(readings()).toEqual([]);
  expect(screen.getByText('No readings yet.')).toBeTruthy();
});

const firingAlert = (rule_id: string, acknowledged: Alert['acknowledged']): Alert => ({
  rule_id,
  rule_name: rule_id,
  rule_kind: 'threshold',
  severity: 'warning',
  state: 'firing',
  since: '2026-12-06T14:00:00Z',
  device_id: '0xplug',
  device_label: 'Heater outlet',
  location: null,
  property: 'power',
  value: 52,
  acknowledged,
});
const acked = { at: '2026-12-06T14:30:00Z', until: null, by: null };

test('the alert badge leaves out an acknowledged alert (alerts-ack.md, Behavior 7)', () => {
  app.alerts = [firingAlert('hot', acked), firingAlert('cold', null)];
  render(DeviceCard, { device: plug(null) });
  expect(screen.getByText('1 alert')).toBeTruthy();
});

test('with every alert acknowledged, the card shows no alert badge', () => {
  app.alerts = [firingAlert('hot', acked)];
  render(DeviceCard, { device: plug(null) });
  expect(screen.queryByText(/alert/)).toBeNull();
});

// docs/specs/derived-humidity.md, Calculated marker
test('a chosen derived reading carries the calculated marker', () => {
  const d = plug(['power', 'dew_point']);
  d.properties = [
    ...d.properties,
    prop('dew_point', { unit: '°C', derived: true, label: 'Dew point' }),
  ];
  d.state = { ...d.state, dew_point: 9.26 };
  render(DeviceCard, { device: d });
  expect(readings()).toEqual(['Power', 'Dew point (calculated)']);
  expect(document.querySelectorAll('dt .calculated')).toHaveLength(1);
});

test('the firmware pill sits beside the card’s other pill (docs/specs/firmware-updates.md, Behavior 22)', () => {
  const firmware = {
    state: 'updating',
    installed: '1',
    available: '2',
    progress: 37,
    remaining: null,
    notes: null,
    source: null,
  } as const;
  render(DeviceCard, { device: { ...plug(null), availability: 'offline', firmware } });
  const pills = [...document.querySelectorAll('.badge')].map((b) => b.textContent?.trim());
  expect(pills).toEqual(['Offline', 'Updating 37%']);
});

test('no firmware pill while up to date', () => {
  const firmware = { state: 'current', installed: '2' } as never;
  render(DeviceCard, { device: { ...plug(null), firmware } });
  expect(screen.queryByText(/Update|Updating/)).toBeNull();
});
