// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { dashboardGroups, isShown, panelsOf } from './locationPanels';
import type { Device, Location, Panel } from './types';

const panel = (id: string, location_id: string, extra: Partial<Panel> = {}): Panel => ({
  kind: 'probe',
  id,
  location_id,
  title: id,
  available: true,
  placed: true,
  installed: true,
  settings: { value: 1 },
  ...extra,
});

const dev = (id: string, label: string, location: Location | null): Device => ({
  id,
  friendly_name: id,
  label,
  location,
  type: null,
  model: null,
  vendor: null,
  description: null,
  power_source: null,
  battery_powered: false,
  in_catalog: true,
  availability: null,
  last_seen: null,
  properties: [],
  state: {},
  stale_after: null,
  designation: null,
});

const garden: Location = { id: 'garden', name: 'Garden', parent: null };
const greenhouse: Location = { id: 'greenhouse', name: 'Greenhouse', parent: 'garden' };
const porch: Location = { id: 'porch', name: 'Porch', parent: null };

describe('isShown', () => {
  test('needs an available panel and settings', () => {
    expect(isShown(panel('a', 'x'))).toBe(true);
    expect(isShown(panel('a', 'x', { available: false }))).toBe(false);
    expect(isShown(panel('a', 'x', { available: false, settings: null }))).toBe(false);
  });

  test('needs its kind installed', () => {
    const gone = { installed: false, available: false, settings: null };
    expect(isShown(panel('a', 'x', gone))).toBe(false);
  });
});

describe('panelsOf', () => {
  test("keeps the location's placed panels in their order", () => {
    const all = [panel('b', 'greenhouse'), panel('a', 'porch'), panel('c', 'greenhouse')];
    expect(panelsOf(all, 'greenhouse').map((p) => p.id)).toEqual(['b', 'c']);
  });

  test('leaves out an unplaced panel', () => {
    expect(panelsOf([panel('a', 'shed', { placed: false })], 'shed')).toEqual([]);
  });
});

describe('dashboardGroups', () => {
  test('orders by layout, shows a location with only panels, and ends with the rest', () => {
    const devices = [
      dev('th', 'Sensor', greenhouse),
      dev('plug', 'Outlet', greenhouse),
      dev('loose', 'Loose', null),
    ];
    const panels = [panel('heater', 'greenhouse'), panel('lamp', 'porch')];
    const groups = dashboardGroups([garden, greenhouse, porch], devices, panels);
    expect(
      groups.map((g) => [g.loc?.id ?? null, g.panels.map((p) => p.id), g.devices.map((d) => d.id)]),
    ).toEqual([
      ['greenhouse', ['heater'], ['plug', 'th']],
      ['porch', ['lamp'], []],
      [null, [], ['loose']],
    ]);
  });

  test('is empty with no devices and no panels', () => {
    expect(dashboardGroups([garden], [], [])).toEqual([]);
  });
});
