// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import {
  dashboardGroups,
  isShown,
  minutes,
  panelsOf,
  sinceText,
  summaryLine,
  type SummaryState,
} from './locationPanels';
import type { CyclesSummary, Device, Location, Panel } from './types';

const TZ = 'America/Chicago';

const panel = (id: string, location_id: string, extra: Partial<Panel> = {}): Panel => ({
  kind: 'cycles',
  id,
  location_id,
  title: id,
  available: true,
  placed: true,
  settings: { device: '0x1', property: 'power', above: 50, compare: null },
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
});

const garden: Location = { id: 'garden', name: 'Garden', parent: null };
const greenhouse: Location = { id: 'greenhouse', name: 'Greenhouse', parent: 'garden' };
const porch: Location = { id: 'porch', name: 'Porch', parent: null };

describe('isShown', () => {
  test('needs an available device and settings', () => {
    expect(isShown(panel('a', 'x'))).toBe(true);
    expect(isShown(panel('a', 'x', { available: false }))).toBe(false);
    expect(isShown(panel('a', 'x', { available: false, settings: null }))).toBe(false);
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

describe('minutes', () => {
  test('shows hours and minutes, or minutes alone under an hour', () => {
    expect(minutes(0)).toBe('0 m');
    expect(minutes(45 * 60 + 20)).toBe('45 m');
    expect(minutes(2 * 3600 + 10 * 60)).toBe('2 h 10 m');
    expect(minutes(3600)).toBe('1 h 0 m');
    expect(minutes(59.6)).toBe('0 m');
  });
});

describe('sinceText', () => {
  test('is the time for today in the site timezone', () => {
    // 20:02 UTC is 14:02 in Chicago (UTC-6).
    expect(sinceText(new Date('2026-11-29T20:02:00Z'), new Date('2026-11-29T21:00:00Z'), TZ)).toBe(
      '14:02',
    );
  });

  test('carries the weekday for an earlier day', () => {
    expect(sinceText(new Date('2026-11-25T03:40:00Z'), new Date('2026-11-29T21:00:00Z'), TZ)).toBe(
      'Tue 21:40',
    );
  });

  test("judges today by the site's calendar, not UTC's", () => {
    // Both Saturday evening in Chicago, though the UTC dates differ.
    expect(sinceText(new Date('2026-11-28T23:00:00Z'), new Date('2026-11-29T03:00:00Z'), TZ)).toBe(
      '17:00',
    );
    // The same UTC date, but Saturday and Sunday in Chicago.
    expect(sinceText(new Date('2026-11-29T05:30:00Z'), new Date('2026-11-29T07:00:00Z'), TZ)).toBe(
      'Sat 23:30',
    );
  });
});

describe('summaryLine', () => {
  const now = new Date('2026-11-29T21:00:00Z');
  const loaded = (s: Partial<CyclesSummary>): SummaryState => ({
    state: 'loaded',
    summary: {
      kind: 'cycles',
      on: true,
      since: null,
      today_starts: 0,
      today_on_seconds: 0,
      ...s,
    },
  });
  const line = (s: SummaryState) => summaryLine('Heater', s, now, TZ);

  test('on now with a start time today', () => {
    expect(
      line(
        loaded({
          on: true,
          since: '2026-11-29T20:02:00Z',
          today_starts: 4,
          today_on_seconds: 7800,
        }),
      ),
    ).toBe('Heater: on now, since 14:02 · 4 times today, 2 h 10 m');
  });

  test('off since an earlier day', () => {
    expect(line(loaded({ on: false, since: '2026-11-25T03:40:00Z' }))).toBe(
      'Heater: off since Tue 21:40 · 0 times today, 0 m',
    );
  });

  test('without a start time, with "time" singular for one', () => {
    expect(line(loaded({ on: true, today_starts: 1, today_on_seconds: 2700 }))).toBe(
      'Heater: on · 1 time today, 45 m',
    );
    expect(line(loaded({ on: false }))).toBe('Heater: off · 0 times today, 0 m');
  });

  test('no recent reading', () => {
    expect(line(loaded({ on: null }))).toBe('Heater: no recent reading');
  });

  test('device unavailable', () => {
    expect(line({ state: 'unavailable' })).toBe('Heater: device unavailable');
  });
});
