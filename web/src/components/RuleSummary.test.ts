// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/automations-by-location.md, acceptance criterion 3.
import { render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test } from 'vitest';
import type { Automation, AutomationStatus } from '../lib/automations';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Site } from '../lib/types';
import RuleSummary from './RuleSummary.svelte';

const LOWER = {
  id: 'lower',
  friendly_name: 'lower',
  label: 'Thermometer Lower',
  properties: [
    { property: 'temperature', type: 'numeric', name: 'temperature', unit: '°C', access: 1 },
  ],
  state: {},
  in_catalog: true,
} as unknown as Device;

function automation(status: Partial<AutomationStatus>, over: Partial<Automation> = {}): Automation {
  return {
    property: 'state',
    winner: 'off',
    fallback: 'on',
    pause_for: 1800,
    paused_until: null,
    rules: [
      {
        id: 7,
        sensor: 'lower',
        property: 'temperature',
        op: 'below',
        value: 12.8,
        hold: 600,
        set: 'on',
      },
    ],
    status: { reason: 'idle', value: null, rule: null, sensor: null, since: null, ...status },
    ...over,
  };
}

beforeEach(() => {
  app.me = testMe(['viewer'], { units: 'fahrenheit', display: { clock: '12h' } });
  app.site = {
    features: { control: true },
    timezone: 'UTC',
    units: { temperature: 'celsius' },
    app_name: 'Sensable',
  } as unknown as Site;
  app.devices = { lower: LOWER };
});

test.each([
  [
    { reason: 'rule', value: 'on', rule: 7, since: '2026-12-06T16:02:00Z' },
    {},
    /^On: Thermometer Lower below 55 °F since 4:02\sPM$/,
  ],
  [{ reason: 'paused' }, { paused_until: '2026-12-06T17:30:00Z' }, /^Paused until 5:30\sPM$/],
  [
    { reason: 'fallback', value: 'on', sensor: 'lower' },
    {},
    /^At its fallback, on: Thermometer Lower is quiet$/,
  ],
  [{ reason: 'idle' }, {}, /^No rule holds$/],
  [{ reason: 'control_off' }, {}, /^Device control is off$/],
  [
    { reason: 'winner', value: 'off', since: '2026-12-06T16:02:00Z' },
    {},
    /^Off: its rules disagree, and off wins since 4:02\sPM$/,
  ],
] as [Partial<AutomationStatus>, Partial<Automation>, RegExp][])(
  'the status reads as a sentence: %o',
  (status, over, expected) => {
    render(RuleSummary, { output: automation(status, over) });
    expect(screen.getByRole('status').textContent?.trim()).toMatch(expected);
  },
);

test('each rule reads as a sentence in the viewer’s unit', () => {
  render(RuleSummary, { output: automation({}) });
  expect(screen.getAllByRole('listitem').map((li) => li.textContent)).toEqual([
    'On when Thermometer Lower below 55 °F for 10 min',
  ]);
});

test('names the winner, the fallback and the pause length', () => {
  const { container } = render(RuleSummary, { output: automation({}) });
  expect(container.textContent?.replace(/\s+/g, ' ')).toContain(
    'When rules disagree, off wins. While a sensor is quiet: on. ' +
      'A switch by hand pauses the rules for 30 min.',
  );
});
