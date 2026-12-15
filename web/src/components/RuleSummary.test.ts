// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/automations-by-location.md, acceptance criterion 3, and
// docs/specs/scheduled-events.md, Behaviors 14 to 17 and acceptance criterion 13.
import { render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
import type { Automation, AutomationEvent, AutomationStatus } from '../lib/automations';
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
    events: [],
    scheduled: null,
    next: null,
    status: {
      reason: 'idle',
      value: null,
      rule: null,
      sensor: null,
      since: null,
      trying_since: null,
      tries: 0,
      ...status,
    },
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
    has_location: true,
  } as unknown as Site;
  app.devices = { lower: LOWER };
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-12-14T12:00:00Z')); // a Monday
});

afterEach(() => vi.useRealTimers());

const flat = (el: Element | null) => el!.textContent!.replace(/\s+/g, ' ').trim();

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

// ---------------------------------------------------------------- scheduled events
const WEEK = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;

function event(over: Partial<AutomationEvent> = {}): AutomationEvent {
  return { id: 1, set: 'on', at: 'time', time: '19:00', offset: 0, days: [...WEEK], ...over };
}

const only = (events: AutomationEvent[], over: Partial<Automation> = {}) =>
  automation({}, { rules: [], events, ...over });

// Behavior 14: [event, the 12-hour sentence, the 24-hour sentence].
const SENTENCES: [string, Partial<AutomationEvent>, string, RegExp][] = [
  ['a time', {}, 'On at 7:00 PM', /^On at 19:00$/],
  ['sunset', { set: 'off', at: 'sunset', time: null }, 'Off at sunset', /^Off at sunset$/],
  [
    'before sunrise',
    { at: 'sunrise', time: null, offset: -30 },
    'On 30 min before sunrise',
    /^On 30 min before sunrise$/,
  ],
  [
    'after sunset on weekdays',
    { set: 'off', at: 'sunset', time: null, offset: 15, days: ['mon', 'tue', 'wed', 'thu', 'fri'] },
    'Off 15 min after sunset, weekdays',
    /^Off 15 min after sunset, weekdays$/,
  ],
  [
    'the weekend',
    { time: '06:30', days: ['sat', 'sun'] },
    'On at 6:30 AM, Sat and Sun',
    /^On at 0?6:30, Sat and Sun$/,
  ],
  [
    'other days',
    { days: ['mon', 'wed', 'fri'] },
    'On at 7:00 PM, Mon, Wed and Fri',
    /^On at 19:00, Mon, Wed and Fri$/,
  ],
];

for (const clock of ['12h', '24h'] as const) {
  test.each(SENTENCES)(
    `an event reads as a sentence in the ${clock} clock: %s`,
    (_, over, h12, h24) => {
      app.me = testMe(['viewer'], { display: { clock } });
      render(RuleSummary, { output: only([event(over)]) });
      const items = screen.getAllByRole('listitem').map(flat);
      expect(items).toHaveLength(1);
      if (clock === '12h') expect(items[0]).toBe(h12);
      else expect(items[0]).toMatch(h24);
    },
  );
}

test('events read after the rules', () => {
  render(RuleSummary, {
    output: automation({}, { events: [event(), event({ id: 2, set: 'off', time: '23:00' })] }),
  });
  expect(screen.getAllByRole('listitem').map(flat)).toEqual([
    'On when Thermometer Lower below 55 °F for 10 min',
    'On at 7:00 PM',
    'Off at 11:00 PM',
  ]);
});

test.each([
  [
    'a sunrise event',
    { at: 'sunrise', time: null, offset: 0 },
    /^On at sunrise \(needs the site's location\)$/,
  ],
  [
    'a sunset event',
    { set: 'off', at: 'sunset', time: null, offset: 20 },
    /^Off 20 min after sunset \(needs the site's location\)$/,
  ],
] as [string, Partial<AutomationEvent>, RegExp][])(
  'without a site location, %s says it needs one',
  (_, over, expected) => {
    app.site = { ...app.site!, has_location: false } as Site;
    render(RuleSummary, { output: only([event(over)]) });
    expect(flat(screen.getByRole('listitem'))).toMatch(expected);
  },
);

test('without a site location, a time event says nothing about it', () => {
  app.site = { ...app.site!, has_location: false } as Site;
  render(RuleSummary, { output: only([event()]) });
  expect(flat(screen.getByRole('listitem'))).toBe('On at 7:00 PM');
});

test('with a site location, a sun event says nothing about it', () => {
  render(RuleSummary, { output: only([event({ at: 'sunset', time: null })]) });
  expect(flat(screen.getByRole('listitem'))).toBe('On at sunset');
});

const SCHEDULED_AT = { value: 'on', at: '2026-12-14T19:00:00Z' } as const;
const scheduled = (status: Partial<AutomationStatus> = {}) =>
  automation(
    { reason: 'event', value: 'on', since: '2026-12-14T19:05:00Z', ...status },
    { rules: [], events: [event()], scheduled: SCHEDULED_AT },
  );

test.each([
  ['12h', /^On: scheduled at 7:00 PM since 7:05 PM$/],
  ['24h', /^On: scheduled at 19:00 since 19:05$/],
] as const)('the event status reads as a sentence in the %s clock', (clock, expected) => {
  app.me = testMe(['viewer'], { display: { clock } });
  render(RuleSummary, { output: scheduled() });
  expect(flat(screen.getByRole('status'))).toMatch(expected);
});

test('an unfollowed value adds when the output started trying, to an event status', () => {
  render(RuleSummary, {
    output: scheduled({ trying_since: '2026-12-14T19:02:00Z', tries: 2 }),
  });
  expect(flat(screen.getByRole('status'))).toBe(
    'On: scheduled at 7:00 PM since 7:05 PM, not followed since 7:02 PM',
  );
});

test('an unfollowed value adds when the output started trying, to a rule status too', () => {
  render(RuleSummary, {
    output: automation({
      reason: 'rule',
      value: 'on',
      rule: 7,
      since: '2026-12-06T16:02:00Z',
      trying_since: '2026-12-06T19:02:00Z',
      tries: 3,
    }),
  });
  expect(flat(screen.getByRole('status'))).toBe(
    'On: Thermometer Lower below 55 °F since 4:02 PM, not followed since 7:02 PM',
  );
});

test('an idle output with events and no rules waits for the next event', () => {
  render(RuleSummary, { output: only([event()]) });
  expect(flat(screen.getByRole('status'))).toBe('Waiting for the next event');
});

test.each([
  ['12h', 'Mon', { value: 'off', at: '2026-12-14T23:00:00Z' }, 'Next: off at 11:00 PM'],
  ['24h', 'Mon', { value: 'off', at: '2026-12-14T23:00:00Z' }, 'Next: off at 23:00'],
  ['12h', 'Tue', { value: 'on', at: '2026-12-15T19:00:00Z' }, 'Next: on Tue at 7:00 PM'],
  ['24h', 'Tue', { value: 'on', at: '2026-12-15T19:00:00Z' }, 'Next: on Tue at 19:00'],
] as const)('the next line in the %s clock, for a %s occurrence', (clock, _, next, expected) => {
  app.me = testMe(['viewer'], { display: { clock } });
  render(RuleSummary, { output: only([event()], { next }) });
  expect(screen.getByText(expected)).toBeTruthy();
});

test('an output with no next occurrence has no next line', () => {
  render(RuleSummary, { output: only([event()]) });
  expect(screen.getByRole('status').textContent).toContain('Waiting for the next event');
  expect(document.body.textContent).not.toContain('Next:');
});

test('an output with only events has no line naming the winner, the fallback and the pause', () => {
  const { container } = render(RuleSummary, { output: only([event()]) });
  expect(screen.getAllByRole('listitem').map(flat)).toEqual(['On at 7:00 PM']);
  expect(container.textContent).not.toContain('When rules disagree');
  expect(container.textContent).not.toContain('While a sensor is quiet');
  expect(container.textContent).not.toContain('pauses the rules');
});

test('an output with rules and events keeps the line naming the winner', () => {
  const { container } = render(RuleSummary, { output: automation({}, { events: [event()] }) });
  expect(screen.getAllByRole('listitem')).toHaveLength(2);
  expect(flat(container)).toContain('When rules disagree, off wins.');
});
