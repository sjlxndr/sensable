// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../../../lib/state.svelte';
import type { Device, Property } from '../../../lib/types';
import DevicePage from '../../../routes/Device.svelte';
import type { PoweredAppliance } from './types';

// jsdom has no canvas: uPlot is replaced by a stand-in that draws nothing.
vi.mock('uplot', () => {
  class FakePlot {
    static paths = { stepped: () => () => null };
    static tzDate = (d: Date) => d;
    setData(): void {}
    setSize(): void {}
    redraw(): void {}
    destroy(): void {}
  }
  return { default: FakePlot };
});

// History requests never answer: this file reads only the device's details.
vi.mock('../../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../../lib/api')>()),
  get: (path: string) =>
    path.startsWith('/alert-events') ? Promise.resolve({ items: [] }) : new Promise(() => {}),
}));

class NoResize {
  observe(): void {}
  disconnect(): void {}
}

function prop(property: string, unit: string, derived = false, label?: string): Property {
  return {
    property,
    source: derived ? 'derived' : 'self-description',
    type: 'numeric',
    name: property,
    label,
    unit,
    access: 1,
    writable: false,
    diagnostic: false,
    derived,
  };
}

function device(id: string): Device {
  return {
    id,
    transport: 'probe',
    friendly_name: id,
    label: id,
    location: null,
    type: 'EndDevice',
    model: 'SNZB-02WD',
    vendor: 'SONOFF',
    description: null,
    power_source: 'Battery',
    battery_powered: true,
    in_catalog: true,
    availability: 'online',
    last_seen: null,
    properties: [
      prop('temperature', '°C'),
      prop('humidity', '%'),
      prop('dew_point', '°C', true, 'Dew point'),
      prop('absolute_humidity', 'g/m³', true, 'Absolute humidity'),
    ],
    state: {},
    stale_after: null,
    designation: null,
    card_properties: null,
    stored_label: null,
    firmware: null,
  };
}

beforeEach(() => {
  vi.stubGlobal('ResizeObserver', NoResize);
  app.devices = { a: device('a'), b: device('b') };
  app.lastEvent = null;
});

afterEach(() => {
  vi.unstubAllGlobals();
});

// docs/specs/chart-panel.md, Pages: the designation shows read-only outside the settings editor.
describe('designation', () => {
  test('shows what the device supplies', () => {
    const d = device('a');
    d.properties.push({ ...prop('power', 'W'), type: 'numeric' });
    const heater: PoweredAppliance = {
      kind: 'powered_appliance',
      name: 'Heater',
      property: 'power',
      above: 50,
    };
    d.designation = heater;
    app.devices = { a: d };
    render(DevicePage, { id: 'a' });
    const info = screen.getByRole('region', { name: 'Device' });
    expect(info.textContent?.replace(/\s+/g, ' ')).toContain(
      'Appliance Heater, running while power is above 50 W',
    );
  });
});
