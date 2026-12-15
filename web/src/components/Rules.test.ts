// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/automations.md, Behaviors 16 to 18 and acceptance criterion 14, and
// docs/specs/scheduled-events.md, Behaviors 12 and 13 and acceptance criterion 13.
import { cleanup, fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import type { Automation, AutomationEvent, AutomationStatus } from '../lib/automations';
import { app } from '../lib/state.svelte';
import { testMe } from '../testing/me';
import type { Device, Property, Site } from '../lib/types';
import Rules from './Rules.svelte';

const api = vi.hoisted(() => ({
  list: [] as unknown[],
  gets: 0,
  sent: [] as { method: string; path: string; body: unknown }[],
  answer: null as unknown,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => {
    api.gets++;
    return Promise.resolve(api.list);
  },
  send: (method: string, path: string, body?: unknown) => {
    api.sent.push({ method, path, body });
    return Promise.resolve(api.answer);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));

function prop(property: string, over: Partial<Property> = {}): Property {
  return {
    property,
    source: 'self-description',
    type: 'numeric',
    name: property,
    access: 1,
    writable: false,
    diagnostic: false,
    derived: false,
    ...over,
  };
}

function dev(id: string, label: string, properties: Property[]): Device {
  return {
    id,
    friendly_name: id,
    label,
    properties,
    state: {},
    in_catalog: true,
  } as unknown as Device;
}

const PLUG = dev('plug', 'Heater', [
  prop('state', { type: 'binary', access: 7, writable: true, value_on: 'ON', value_off: 'OFF' }),
  prop('power', { unit: 'W' }),
]);
const LOWER = dev('lower', 'Thermometer Lower', [
  prop('temperature', { unit: '°C' }),
  prop('humidity', { unit: '%' }),
]);

function automation(status: Partial<AutomationStatus>, over: Partial<Automation> = {}): Automation {
  return {
    property: 'state',
    winner: 'off',
    fallback: 'on',
    pause_for: 3600,
    paused_until: null,
    rules: [
      {
        id: 7,
        sensor: 'lower',
        property: 'temperature',
        op: 'below',
        value: 12.8,
        hold: 0,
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
  api.list = [];
  api.gets = 0;
  api.sent = [];
  api.answer = null;
  app.me = testMe(['viewer'], { units: 'fahrenheit', display: { clock: '12h' } });
  app.site = {
    features: { control: true },
    timezone: 'UTC',
    units: { temperature: 'celsius' },
    app_name: 'Sensable',
    has_location: true,
  } as unknown as Site;
  app.devices = { plug: PLUG, lower: LOWER };
  app.automationChanges = {};
});

async function show(): Promise<HTMLElement> {
  render(Rules, { device: PLUG });
  await settle();
  return screen.getByRole('region', { name: 'Automation rules' });
}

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
  async (status, over, expected) => {
    api.list = [automation(status, over)];
    const section = await show();
    expect(within(section).getByRole('status').textContent?.trim()).toMatch(expected);
  },
);

test('rules read as sentences in the viewer’s unit, with the property when not the first', async () => {
  api.list = [
    automation(
      {},
      {
        rules: [
          {
            id: 1,
            sensor: 'lower',
            property: 'temperature',
            op: 'below',
            value: 12.8,
            hold: 600,
            set: 'on',
          },
          {
            id: 2,
            sensor: 'lower',
            property: 'humidity',
            op: 'above',
            value: 90,
            hold: 0,
            set: 'off',
          },
        ],
      },
    ),
  ];
  const items = within(await show())
    .getAllByRole('listitem')
    .map((li) => li.textContent);
  expect(items).toEqual([
    'On when Thermometer Lower below 55 °F for 10 min',
    'Off when Thermometer Lower humidity above 90 %',
  ]);
});

// Issue #197: a sensor's main reading is its first ranked measurement, not its first numeric property.
const ATTIC = {
  ...dev('attic', 'Attic thermometer', [
    prop('battery', { unit: '%' }),
    prop('temperature', { unit: '°C' }),
    prop('humidity', { unit: '%' }),
  ]),
  state: { battery: 90, temperature: 20, humidity: 50 },
} as Device;

test('a new rule starts on the first sensor’s main reading, not its battery', async () => {
  app.me = testMe(['admin']);
  app.devices = { plug: PLUG, attic: ATTIC };
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add rules' }));
  await fireEvent.click(within(section).getByRole('button', { name: 'Add a rule' }));
  expect(within(section).getByRole('combobox', { name: 'When' })).toHaveProperty('value', 'attic');
  expect(within(section).getByRole('combobox', { name: 'Reading' })).toHaveProperty(
    'value',
    'temperature',
  );
});

test('picking a sensor picks its main reading', async () => {
  app.me = testMe(['admin']);
  app.devices = { plug: PLUG, lower: LOWER, attic: ATTIC };
  api.list = [automation({})];
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Edit rules' }));
  await fireEvent.change(within(section).getByRole('combobox', { name: 'When' }), {
    target: { value: 'attic' },
  });
  expect(within(section).getByRole('combobox', { name: 'Reading' })).toHaveProperty(
    'value',
    'temperature',
  );
});

test.each([
  [
    'a thermometer that has not reported, its battery diagnostic',
    'temperature',
    [prop('battery', { unit: '%', diagnostic: true }), prop('temperature', { unit: '°C' })],
  ],
  [
    'a sensor with only diagnostic readings',
    'battery',
    [prop('battery', { unit: '%', diagnostic: true }), prop('voltage', { diagnostic: true })],
  ],
] as [string, string, Property[]][])('picking %s picks %s', async (_, reading, properties) => {
  app.me = testMe(['admin']);
  app.devices = { plug: PLUG, lower: LOWER, new: dev('new', 'New sensor', properties) };
  api.list = [automation({})];
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Edit rules' }));
  await fireEvent.change(within(section).getByRole('combobox', { name: 'When' }), {
    target: { value: 'new' },
  });
  expect(within(section).getByRole('combobox', { name: 'Reading' })).toHaveProperty(
    'value',
    reading,
  );
});

test('a rule names the property unless it is the sensor’s main reading', async () => {
  app.devices = { plug: PLUG, attic: ATTIC };
  api.list = [
    automation(
      {},
      {
        rules: [
          {
            id: 1,
            sensor: 'attic',
            property: 'temperature',
            op: 'below',
            value: 12.8,
            hold: 0,
            set: 'on',
          },
          {
            id: 2,
            sensor: 'attic',
            property: 'battery',
            op: 'below',
            value: 20,
            hold: 0,
            set: 'off',
          },
        ],
      },
    ),
  ];
  const items = within(await show())
    .getAllByRole('listitem')
    .map((li) => li.textContent);
  expect(items).toEqual([
    'On when Attic thermometer below 55 °F',
    'Off when Attic thermometer battery below 20 %',
  ]);
});

test('a rule on the main reading of a sensor that has not reported leaves it unnamed', async () => {
  const quiet = dev('quiet', 'Attic thermometer', [
    prop('battery', { unit: '%', diagnostic: true }),
    prop('temperature', { unit: '°C' }),
  ]);
  app.devices = { plug: PLUG, quiet };
  api.list = [
    automation(
      {},
      {
        rules: [
          {
            id: 1,
            sensor: 'quiet',
            property: 'temperature',
            op: 'below',
            value: 12.8,
            hold: 0,
            set: 'on',
          },
        ],
      },
    ),
  ];
  const items = within(await show())
    .getAllByRole('listitem')
    .map((li) => li.textContent);
  expect(items).toEqual(['On when Attic thermometer below 55 °F']);
});

test('a viewer with Celsius sees the stored value', async () => {
  app.me = testMe(['viewer'], { units: 'celsius' });
  api.list = [automation({})];
  expect(within(await show()).getByRole('listitem').textContent).toBe(
    'On when Thermometer Lower below 12.8 °C',
  );
});

test('the form is for admins only', async () => {
  api.list = [automation({})];
  for (const roles of [['viewer'], ['operator']]) {
    app.me = testMe(roles);
    const section = await show();
    expect(within(section).queryByRole('button', { name: 'Edit rules' })).toBeNull();
    expect(within(section).queryByRole('button', { name: 'Remove all' })).toBeNull();
    cleanup();
  }
  app.me = testMe(['admin']);
  expect(within(await show()).getByRole('button', { name: 'Edit rules' })).toBeTruthy();
});

test('the form sends the value back in °C, durations in seconds', async () => {
  app.me = testMe(['admin'], { units: 'fahrenheit' });
  api.list = [automation({})];
  api.answer = automation({});
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Edit rules' }));
  const value = within(section).getByRole('spinbutton', { name: 'Value (°F)' }) as HTMLInputElement;
  expect(value.value).toBe('55.04');
  await fireEvent.input(value, { target: { value: '50' } });
  await fireEvent.input(
    within(section).getByRole('spinbutton', { name: 'For at least (minutes)' }),
    {
      target: { value: '5' },
    },
  );
  await fireEvent.change(
    within(section).getByRole('combobox', { name: 'While a sensor is quiet' }),
    {
      target: { value: 'off' },
    },
  );
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  expect(api.sent).toHaveLength(1);
  const { method, path, body } = api.sent[0]!;
  expect([method, path]).toEqual(['PUT', '/devices/plug/automation/state']);
  const b = body as {
    fallback: string;
    pause_for: number;
    rules: { value: number; hold: number }[];
  };
  expect(b.fallback).toBe('off');
  expect(b.pause_for).toBe(3600);
  expect(b.rules[0]!.value).toBeCloseTo(10, 6);
  expect(b.rules[0]!.hold).toBe(300);
});

test('Remove all sends the DELETE', async () => {
  app.me = testMe(['admin']);
  api.list = [automation({})];
  vi.stubGlobal('confirm', () => true);
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Remove all' }));
  await settle();
  expect(api.sent.map((s) => [s.method, s.path])).toEqual([
    ['DELETE', '/devices/plug/automation/state'],
  ]);
  vi.unstubAllGlobals();
});

test.each([
  [['viewer'], true, false],
  [['operator'], true, true],
  [['admin'], true, true],
  [['operator'], false, false],
])('Resume for %o while paused %s: shown %s', async (roles, paused, shown) => {
  app.me = testMe(roles);
  api.list = [
    automation(paused ? { reason: 'paused' } : {}, {
      paused_until: paused ? '2026-12-06T17:30:00Z' : null,
    }),
  ];
  const button = within(await show()).queryByRole('button', { name: 'Resume' });
  expect(!!button).toBe(shown);
  if (button) {
    await fireEvent.click(button);
    expect(api.sent.map((s) => [s.method, s.path])).toEqual([
      ['POST', '/devices/plug/automation/state/resume'],
    ]);
  }
});

test('an automation event for the device reads the rules again', async () => {
  api.list = [automation({ reason: 'idle' })];
  const section = await show();
  expect(api.gets).toBe(1);
  api.list = [automation({ reason: 'control_off' })];
  app.automationChanges.other = 1;
  await settle();
  expect(api.gets).toBe(1);
  app.automationChanges.plug = 1;
  await settle();
  expect(api.gets).toBe(2);
  expect(within(section).getByRole('status').textContent?.trim()).toBe('Device control is off');
});

test('the section shows with control off only while the device has rules', async () => {
  app.site = {
    features: { control: false },
    timezone: 'UTC',
    units: { temperature: 'celsius' },
  } as unknown as Site;
  render(Rules, { device: PLUG });
  await settle();
  expect(screen.queryByRole('region', { name: 'Automation rules' })).toBeNull();
  cleanup();
  api.list = [automation({ reason: 'control_off' })];
  expect(await show()).toBeTruthy();
});

test('a device with no on/off control has no section', async () => {
  render(Rules, { device: LOWER });
  await settle();
  expect(screen.queryByRole('region', { name: 'Automation rules' })).toBeNull();
});

test('a device and sensor whose IDs hold a colon are encoded in the URL and sent as they are', async () => {
  // docs/specs/transports.md, criterion 9.
  const plug = { ...PLUG, id: 'zigbee:0x282c020000000003' };
  const lower = { ...LOWER, id: 'zigbee:0xa4c1380000000001' };
  app.me = testMe(['admin']);
  app.devices = { [plug.id]: plug, [lower.id]: lower };
  const own = automation({});
  own.rules[0]!.sensor = lower.id;
  api.list = [own];
  api.answer = own;
  render(Rules, { device: plug });
  await settle();
  const section = screen.getByRole('region', { name: 'Automation rules' });
  expect(within(section).getByText(/Thermometer Lower/)).toBeTruthy();
  await fireEvent.click(within(section).getByRole('button', { name: 'Edit rules' }));
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  const { method, path, body } = api.sent[0]!;
  expect([method, path]).toEqual(['PUT', '/devices/zigbee%3A0x282c020000000003/automation/state']);
  expect((body as { rules: { sensor: string }[] }).rules[0]!.sensor).toBe(lower.id);
});

// ---------------------------------------------------------------- scheduled events
const WEEK = ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'] as const;
const DAY_NAMES = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const OFFSET = 'Offset (minutes, before is negative)';

function event(over: Partial<AutomationEvent> = {}): AutomationEvent {
  return { id: 1, set: 'on', at: 'time', time: '19:00', offset: 0, days: [...WEEK], ...over };
}

const SUNSET = event({
  id: 2,
  set: 'off',
  at: 'sunset',
  time: null,
  offset: -30,
  days: ['mon', 'tue', 'wed', 'thu', 'fri'],
});

async function editing(list: Automation[] = [automation({})]): Promise<HTMLElement> {
  app.me = testMe(['admin']);
  api.list = list;
  api.answer = list[0] ?? automation({});
  const section = await show();
  await fireEvent.click(
    within(section).getByRole('button', { name: list.length ? 'Edit rules' : 'Add rules' }),
  );
  return section;
}

// The rule and event fieldsets, not the Days group each event holds.
const groupNames = (section: HTMLElement) =>
  within(section)
    .queryAllByRole('group')
    .filter((g) => !g.parentElement?.closest('fieldset'))
    .map((g) => g.querySelector('legend')?.textContent);

const eventGroup = (section: HTMLElement, n: number) =>
  within(within(section).getByRole('group', { name: `Event ${n}` }));

const days = (g: ReturnType<typeof eventGroup>) =>
  DAY_NAMES.map(
    (d) =>
      (
        within(g.getByRole('group', { name: 'Days' })).getByRole('checkbox', {
          name: d,
        }) as HTMLInputElement
      ).checked,
  );

test('the form lists each event in a fieldset after the rules, with its fields filled in', async () => {
  const section = await editing([automation({}, { events: [event(), SUNSET] })]);
  expect(groupNames(section)).toEqual(['Rule 1', 'Event 1', 'Event 2']);
  const rule = within(section).getByRole('group', { name: 'Rule 1' });
  const first = within(section).getByRole('group', { name: 'Event 1' });
  expect(rule.compareDocumentPosition(first) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();

  const one = eventGroup(section, 1);
  expect((one.getByRole('combobox', { name: 'Turn' }) as HTMLSelectElement).value).toBe('on');
  const at = one.getByRole('combobox', { name: 'At' }) as HTMLSelectElement;
  expect(at.value).toBe('time');
  expect([...at.options].map((o) => o.textContent)).toEqual(['A time', 'Sunrise', 'Sunset']);
  expect((one.getByLabelText('Time') as HTMLInputElement).value).toBe('19:00');
  expect(one.queryByLabelText(OFFSET)).toBeNull();
  expect(days(one)).toEqual([true, true, true, true, true, true, true]);
  expect(one.getByRole('button', { name: 'Remove event' })).toBeTruthy();

  const two = eventGroup(section, 2);
  expect((two.getByRole('combobox', { name: 'Turn' }) as HTMLSelectElement).value).toBe('off');
  expect((two.getByRole('combobox', { name: 'At' }) as HTMLSelectElement).value).toBe('sunset');
  expect((two.getByRole('spinbutton', { name: OFFSET }) as HTMLInputElement).value).toBe('-30');
  expect(two.queryByLabelText('Time')).toBeNull();
  expect(days(two)).toEqual([true, true, true, true, true, false, false]);
});

test('Add an event adds a fieldset with Turn On, A time, and all seven days checked', async () => {
  const section = await editing();
  expect(groupNames(section)).toEqual(['Rule 1']);
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  expect(groupNames(section)).toEqual(['Rule 1', 'Event 1']);
  const g = eventGroup(section, 1);
  expect((g.getByRole('combobox', { name: 'Turn' }) as HTMLSelectElement).value).toBe('on');
  expect((g.getByRole('combobox', { name: 'At' }) as HTMLSelectElement).value).toBe('time');
  expect(days(g)).toEqual([true, true, true, true, true, true, true]);
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  expect(groupNames(section)).toEqual(['Rule 1', 'Event 1', 'Event 2']);
});

test('Remove event removes that event and renumbers the rest', async () => {
  const section = await editing([automation({}, { events: [event(), SUNSET] })]);
  await fireEvent.click(eventGroup(section, 1).getByRole('button', { name: 'Remove event' }));
  expect(groupNames(section)).toEqual(['Rule 1', 'Event 1']);
  const at = eventGroup(section, 1).getByRole('combobox', { name: 'At' }) as HTMLSelectElement;
  expect(at.value).toBe('sunset');
});

test('picking Sunrise or Sunset swaps the time field for the offset, and A time swaps it back', async () => {
  const section = await editing();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  const g = eventGroup(section, 1);
  expect(g.getByLabelText('Time')).toBeTruthy();
  await fireEvent.change(g.getByRole('combobox', { name: 'At' }), { target: { value: 'sunrise' } });
  expect(g.queryByLabelText('Time')).toBeNull();
  expect(g.getByRole('spinbutton', { name: OFFSET })).toBeTruthy();
  await fireEvent.change(g.getByRole('combobox', { name: 'At' }), { target: { value: 'time' } });
  expect(g.getByLabelText('Time')).toBeTruthy();
  expect(g.queryByRole('spinbutton', { name: OFFSET })).toBeNull();
});

test('Save sends the rules and the events in the PUT body', async () => {
  const section = await editing([automation({}, { events: [SUNSET] })]);
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  await fireEvent.input(eventGroup(section, 2).getByLabelText('Time'), {
    target: { value: '19:00' },
  });
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  expect(api.sent).toHaveLength(1);
  const { method, path, body } = api.sent[0]!;
  expect([method, path]).toEqual(['PUT', '/devices/plug/automation/state']);
  const b = body as { rules: { sensor: string }[]; events: Record<string, unknown>[] };
  expect(b.rules).toHaveLength(1);
  expect(b.rules[0]!.sensor).toBe('lower');
  expect(b.events).toEqual([
    {
      set: 'off',
      at: 'sunset',
      time: null,
      offset: -30,
      days: ['mon', 'tue', 'wed', 'thu', 'fri'],
    },
    { set: 'on', at: 'time', time: '19:00', offset: 0, days: [...WEEK] },
  ]);
});

test('an edited event is sent with its turn, offset and the days left checked, and no id', async () => {
  const section = await editing([automation({}, { events: [event()] })]);
  const g = eventGroup(section, 1);
  await fireEvent.change(g.getByRole('combobox', { name: 'Turn' }), { target: { value: 'off' } });
  await fireEvent.change(g.getByRole('combobox', { name: 'At' }), { target: { value: 'sunrise' } });
  await fireEvent.input(g.getByRole('spinbutton', { name: OFFSET }), { target: { value: '-45' } });
  await fireEvent.click(g.getByRole('checkbox', { name: 'Sat' }));
  await fireEvent.click(g.getByRole('checkbox', { name: 'Sun' }));
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  const b = api.sent[0]!.body as { events: Record<string, unknown>[] };
  expect(b.events).toHaveLength(1);
  const e = b.events[0]!;
  expect(e).toMatchObject({
    set: 'off',
    at: 'sunrise',
    offset: -45,
    days: ['mon', 'tue', 'wed', 'thu', 'fri'],
  });
  expect(e.time ?? null).toBeNull();
  expect(e).not.toHaveProperty('id');
});

test('Edit rules on an output with events and no rules opens with no rule', async () => {
  const section = await editing([automation({}, { rules: [], events: [event()] })]);
  expect(groupNames(section)).toEqual(['Event 1']);
  expect(within(section).getByRole('button', { name: 'Add a rule' })).toBeTruthy();
});

test('Add rules opens the form with the output’s settings and no rule or event', async () => {
  const section = await editing([]);
  expect(groupNames(section)).toEqual([]);
  expect(within(section).getByRole('combobox', { name: 'When rules disagree' })).toBeTruthy();
  expect(within(section).getByRole('button', { name: 'Add a rule' })).toBeTruthy();
  expect(within(section).getByRole('button', { name: 'Add an event' })).toBeTruthy();
});

test('Save with no rule and no event asks for one and sends nothing', async () => {
  const section = await editing([]);
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  expect(api.sent).toEqual([]);
  expect(within(section).getByRole('alert').textContent).toBe('Add a rule or an event to save.');
});

test('the ask for a rule or event goes once one is added, and on Cancel', async () => {
  const section = await editing([]);
  const save = async () => {
    await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
    expect(within(section).getByRole('alert').textContent).toBe('Add a rule or an event to save.');
  };
  await save();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  expect(within(section).queryByRole('alert')).toBeNull();
  await fireEvent.click(within(section).getByRole('button', { name: 'Remove event' }));
  await save();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add a rule' }));
  expect(within(section).queryByRole('alert')).toBeNull();
  await fireEvent.click(within(section).getByRole('button', { name: 'Remove rule' }));
  await save();
  await fireEvent.click(within(section).getByRole('button', { name: 'Cancel' }));
  expect(within(section).queryByRole('alert')).toBeNull();
});

test('an event-only output saves with no rules, and keeps its winner and fallback fields', async () => {
  const section = await editing([automation({}, { rules: [], events: [event()] })]);
  expect(within(section).getByRole('combobox', { name: 'When rules disagree' })).toBeTruthy();
  expect(within(section).getByRole('combobox', { name: 'While a sensor is quiet' })).toBeTruthy();
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  const b = api.sent[0]!.body as { rules: unknown[]; events: unknown[]; winner: string };
  expect(b.rules).toEqual([]);
  expect(b.events).toHaveLength(1);
  expect(b.winner).toBe('off');
});

test('with a site location a new event can choose Sunrise and Sunset, with no note', async () => {
  const section = await editing();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  const at = eventGroup(section, 1).getByRole('combobox', { name: 'At' }) as HTMLSelectElement;
  expect([...at.options].map((o) => [o.value, o.disabled])).toEqual([
    ['time', false],
    ['sunrise', false],
    ['sunset', false],
  ]);
  expect(at.getAttribute('aria-describedby')).toBeNull();
});

test('without a site location a new event cannot choose Sunrise or Sunset, and a note names the Site settings', async () => {
  app.site = { ...app.site!, has_location: false } as Site;
  const section = await editing();
  await fireEvent.click(within(section).getByRole('button', { name: 'Add an event' }));
  const at = eventGroup(section, 1).getByRole('combobox', { name: 'At' }) as HTMLSelectElement;
  const sun = [...at.options].filter((o) => o.value === 'sunrise' || o.value === 'sunset');
  expect(sun.every((o) => o.disabled)).toBe(true);
  expect(at.value).toBe('time');
  const note = document.getElementById(at.getAttribute('aria-describedby') ?? '');
  expect(note).not.toBeNull();
  expect(note!.textContent).toContain('Site settings');
});

test('without a site location an event saved with sunset keeps it, and is sent that way', async () => {
  app.site = { ...app.site!, has_location: false } as Site;
  const section = await editing([automation({}, { events: [SUNSET] })]);
  const at = eventGroup(section, 1).getByRole('combobox', { name: 'At' }) as HTMLSelectElement;
  expect(at.value).toBe('sunset');
  await fireEvent.click(within(section).getByRole('button', { name: 'Save' }));
  await settle();
  const b = api.sent[0]!.body as { events: { at: string; offset: number }[] };
  expect(b.events.map((e) => [e.at, e.offset])).toEqual([['sunset', -30]]);
});

test('Remove all asks about every rule and event for the property', async () => {
  app.me = testMe(['admin']);
  api.list = [automation({}, { events: [event()] })];
  const asked: string[] = [];
  vi.stubGlobal('confirm', (message: string) => {
    asked.push(message);
    return false;
  });
  const section = await show();
  await fireEvent.click(within(section).getByRole('button', { name: 'Remove all' }));
  await settle();
  vi.unstubAllGlobals();
  expect(asked).toEqual(['Remove every rule and event for State?']);
  expect(api.sent).toEqual([]);
});

test('an event-only output shows its sentences, and no rules line, in the section', async () => {
  api.list = [
    automation({}, { rules: [], events: [event({ set: 'off', at: 'sunset', time: null })] }),
  ];
  const section = await show();
  const items = within(section).getAllByRole('listitem');
  expect(items.map((li) => li.textContent)).toEqual(['Off at sunset']);
  expect(within(section).getByRole('status').textContent?.trim()).toBe(
    'Waiting for the next event',
  );
  expect(section.textContent).not.toContain('When rules disagree');
});
