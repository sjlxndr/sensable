// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { AlertRule, Me, Prefs, Site } from '../lib/types';
import { transportEntry } from '../testing/transports';
import SettingsPage from './Settings.svelte';

vi.mock('../panels/registry', async () => ({
  PANEL_KINDS: { probe: (await import('../testing/probes')).probe },
}));

const RULES: AlertRule[] = [
  { id: 'offline', name: 'Device offline', kind: 'offline', severity: 'warning' },
  { id: 'too-hot', name: 'Too hot', kind: 'threshold', severity: 'critical' },
];
const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
/** While set, saves wait here until the test answers them. */
const held = vi.hoisted(() => ({ list: null as (() => void)[] | null }));
/** Web Push in this browser: supported or not, and the subscription the browser holds. */
const push = vi.hoisted(() => ({
  ok: false,
  endpoint: null as string | null,
  me: null as unknown,
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: (path: string) =>
    Promise.resolve(path === '/alert-rules' ? RULES : path === '/me' ? push.me : []),
  send: (method: string, path: string, body: unknown) => {
    sent.push({ method, path, body });
    const p = app.me!.prefs;
    const b = body as Partial<{ push: object; display: object }>;
    const reply = {
      ...p,
      ...b,
      push: { ...p.push, ...b.push },
      display: { ...p.display, ...b.display },
    };
    if (!held.list) return Promise.resolve(reply);
    return new Promise((done) => held.list!.push(() => done(reply)));
  },
}));
vi.mock('../lib/push', async (actual) => ({
  ...(await actual<typeof import('../lib/push')>()),
  pushSupport: () => (push.ok ? { ok: true } : { ok: false, reason: 'unsupported' }),
  currentSubscription: () =>
    Promise.resolve(push.endpoint ? ({ endpoint: push.endpoint } as PushSubscription) : null),
  subscribe: () => {
    push.endpoint = 'https://push.example.com/send/abc';
    return Promise.resolve({ id: 's1' });
  },
  unsubscribe: () => {
    push.endpoint = null;
    return Promise.resolve();
  },
}));

const prefs = (): Prefs => ({
  units: null,
  push: {
    enabled: true,
    min_severity: 'warning',
    resolved: true,
    muted_rules: [],
    muted_locations: ['gone'],
    sticky_critical: true,
  },
  display: { theme: 'system', clock: null, range_hours: 24 },
});

const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  sent.length = 0;
  held.list = null;
  push.ok = false;
  push.endpoint = null;
  push.me = null;
  app.site = {
    locations: [
      { id: 'house', name: 'House', parent: null },
      { id: 'kitchen', name: 'Kitchen', parent: 'house' },
      { id: 'shed', name: 'Shed', parent: null },
    ],
    units: { temperature: 'celsius' },
    timezone: 'UTC',
    device_settings_source: 'database',
    features: { control: false, pairing: true, push: false },
    transports: [transportEntry()],
  } as unknown as Site;
  app.me = {
    email: 'a@example.com',
    roles: ['admin'],
    prefs: prefs(),
    vapid_public_key: null,
    push_subscriptions: [],
  } as unknown as Me;
  app.panels = [];
});

afterEach(() => {
  app.me = null;
  app.site = null;
});

describe('Settings', () => {
  test("holds an admin's own settings and About, and no admin section", () => {
    render(SettingsPage);
    expect(screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)).toEqual([
      'Account',
      'Display',
      'Notifications',
      'About',
    ]);
  });

  test('About names the app by its own name (app-name.md)', () => {
    app.site = { ...app.site!, app_name: 'Garden Sense', version: '1.2.3' } as Site;
    render(SettingsPage);
    const about = screen.getByRole('heading', { name: 'About' }).closest('section')!;
    expect(within(about).getByText('Garden Sense')).toBeTruthy();
    expect(within(about).queryByText('Sensable')).toBeNull();
  });
});

// docs/specs/transports.md, criteria 16, 27 and 36.
describe('About lists the enabled transports', () => {
  const about = () => screen.getByRole('heading', { name: 'About' }).closest('section')!;
  const item = (title: string) =>
    within(about())
      .getByRole('heading', { name: new RegExp(`^${title}`) })
      .closest('li')!;
  const text = (el: Element) => el.textContent!.replace(/\s+/g, ' ').trim();

  test('each by title, with its connection, its network and its facts', () => {
    app.site = {
      ...app.site!,
      transports: [
        transportEntry({
          title: 'Alpha',
          upstream: 'online',
          facts: [
            { label: 'Version', value: '2.1.3' },
            { label: 'Channel', value: 15 },
          ],
        }),
        transportEntry({ kind: 'beta', title: 'Beta', connected: false }),
      ],
    } as Site;
    render(SettingsPage);
    const rows = (li: Element) => [...li.querySelectorAll('dt, dd')].map(text);
    expect(rows(item('Alpha'))).toEqual([
      'Connection',
      'Connected',
      'Status',
      'Online',
      'Version',
      '2.1.3',
      'Channel',
      '15',
    ]);
    expect(rows(item('Beta'))).toEqual(['Connection', 'Disconnected']);
  });

  test('labels an experimental transport, and only that one', () => {
    app.site = {
      ...app.site!,
      transports: [
        transportEntry({ title: 'Alpha' }),
        transportEntry({ kind: 'beta', title: 'Beta', experimental: true }),
      ],
    } as Site;
    render(SettingsPage);
    expect(within(item('Beta')).getByText('Experimental')).toBeTruthy();
    expect(within(item('Alpha')).queryByText('Experimental')).toBeNull();
  });

  // criterion 12: no Zigbee2MQTT status while it is not enabled.
  test('says when none is enabled', () => {
    app.site = { ...app.site!, transports: [] } as Site;
    render(SettingsPage);
    expect(within(about()).getByText('No transport is enabled.')).toBeTruthy();
    expect(within(about()).queryByRole('listitem')).toBeNull();
  });
});

// docs/specs/user-prefs.md, rule 2
describe('mutes', () => {
  const mute = () => screen.getByRole('group', { name: 'Mute' });

  test('lists every rule and every location, the tree shown by indent', async () => {
    render(SettingsPage);
    await settle();
    const boxes = within(mute()).getAllByRole('checkbox');
    expect(boxes.map((b) => b.closest('label')!.textContent!.replace(/\s+/g, ' ').trim())).toEqual([
      'Device offline (warning)',
      'Too hot (critical)',
      'House',
      'Kitchen',
      'Shed',
    ]);
    const kitchen = within(mute()).getByRole('checkbox', { name: 'Kitchen' });
    expect(kitchen.closest('li')!.parentElement!.closest('li')!.textContent).toContain('House');
  });

  test('ticking a rule saves it to the rule mutes, and clearing it takes it out', async () => {
    render(SettingsPage);
    await settle();
    await fireEvent.click(within(mute()).getByRole('checkbox', { name: /Too hot/ }));
    await settle();
    await fireEvent.click(within(mute()).getByRole('checkbox', { name: /Too hot/ }));
    await settle();
    expect(sent).toEqual([
      { method: 'PATCH', path: '/me/preferences', body: { push: { muted_rules: ['too-hot'] } } },
      { method: 'PATCH', path: '/me/preferences', body: { push: { muted_rules: [] } } },
    ]);
  });

  test('two ticks before the first save answers both stay muted', async () => {
    render(SettingsPage);
    await settle();
    held.list = [];
    await fireEvent.click(within(mute()).getByRole('checkbox', { name: /Too hot/ }));
    await fireEvent.click(within(mute()).getByRole('checkbox', { name: /Device offline/ }));
    expect(sent.map((s) => s.body)).toEqual([
      { push: { muted_rules: ['too-hot'] } },
      { push: { muted_rules: ['too-hot', 'offline'] } },
    ]);
  });

  test('ticking a location saves it, keeping an id that names no location', async () => {
    render(SettingsPage);
    await settle();
    await fireEvent.click(within(mute()).getByRole('checkbox', { name: 'House' }));
    await settle();
    expect(sent).toEqual([
      {
        method: 'PATCH',
        path: '/me/preferences',
        body: { push: { muted_locations: ['gone', 'house'] } },
      },
    ]);
    expect(within(mute()).getByRole('checkbox', { name: 'House' })).toHaveProperty('checked', true);
  });
});

// docs/specs/user-prefs.md, rules 5, 7 and 8
describe('one key per save', () => {
  test('sticky critical alerts', async () => {
    render(SettingsPage);
    await fireEvent.click(
      screen.getByRole('checkbox', { name: 'Keep critical alerts on screen until I dismiss them' }),
    );
    await settle();
    expect(sent.map((s) => s.body)).toEqual([{ push: { sticky_critical: false } }]);
  });

  test('clock', async () => {
    render(SettingsPage);
    await fireEvent.change(screen.getByRole('combobox', { name: 'Clock' }), {
      target: { value: '24h' },
    });
    await settle();
    expect(sent.map((s) => s.body)).toEqual([{ display: { clock: '24h' } }]);
  });

  test('clock back to the browser default', async () => {
    app.me!.prefs.display.clock = '12h';
    render(SettingsPage);
    await fireEvent.change(screen.getByRole('combobox', { name: 'Clock' }), {
      target: { value: '' },
    });
    await settle();
    expect(sent.map((s) => s.body)).toEqual([{ display: { clock: null } }]);
  });

  test('theme', async () => {
    render(SettingsPage);
    const theme = screen.getByRole('combobox', { name: 'Theme' }) as HTMLSelectElement;
    expect([...theme.options].map((o) => o.textContent)).toEqual(['System', 'Light', 'Dark']);
    await fireEvent.change(theme, { target: { value: 'dark' } });
    await settle();
    expect(sent.map((s) => s.body)).toEqual([{ display: { theme: 'dark' } }]);
    expect(app.me!.prefs.display.theme).toBe('dark');
  });

  test('temperature unit', async () => {
    render(SettingsPage);
    await fireEvent.change(screen.getByRole('combobox', { name: /Temperature unit/ }), {
      target: { value: 'fahrenheit' },
    });
    await settle();
    expect(sent.map((s) => s.body)).toEqual([{ units: 'fahrenheit' }]);
  });

  // WCAG 2.2, 4.1.3: a live region is announced when its text changes after it is in the page,
  // so the status line is there, empty, before a save fills it.
  test('the status line is in the page before a save fills it', async () => {
    render(SettingsPage);
    await settle();
    const lines = screen.queryAllByRole('status');
    await fireEvent.change(screen.getByRole('combobox', { name: 'Theme' }), {
      target: { value: 'dark' },
    });
    await settle();
    expect(lines).toContain(screen.getByText('Saved.'));
  });
});

// docs/specs/user-prefs.md, rule 7
describe('times on Settings', () => {
  test("follow the user's clock", () => {
    app.me!.prefs.display.clock = '24h';
    app.me!.push_subscriptions = [
      {
        id: 's1',
        endpoint_host: 'push.example.net',
        user_agent: null,
        created_at: '2026-01-01T15:05:00Z',
      },
    ] as Me['push_subscriptions'];
    render(SettingsPage);
    const added = screen.getByText(/^added /).textContent!;
    expect(added).toContain('15:05');
    expect(added).not.toMatch(/PM/i);
  });
});

// docs/specs/devices-page.md, Behavior 8 and criterion 6 (#165).
describe('notifications in this browser', () => {
  const subscribed = (): Me =>
    ({
      ...app.me!,
      push_subscriptions: [
        {
          id: 's1',
          endpoint_host: 'push.example.com',
          user_agent: 'Firefox',
          created_at: '2026-12-06T12:00:00Z',
        },
      ],
    }) as unknown as Me;

  beforeEach(() => {
    push.ok = true;
    app.site = { ...app.site!, features: { ...app.site!.features, push: true } } as Site;
    app.me = { ...app.me!, vapid_public_key: 'key' } as Me;
  });

  test('names the browser when turning notifications on and off', async () => {
    push.me = subscribed();
    render(SettingsPage);
    await settle();
    await fireEvent.click(
      screen.getByRole('button', { name: 'Turn on notifications in this browser' }),
    );
    await settle();
    expect(screen.getByText('Notifications are on in this browser.')).toBeTruthy();
    expect(screen.getByText('On in this browser')).toBeTruthy();
    expect(screen.getByRole('heading', { name: 'Where you get notifications' })).toBeTruthy();

    push.me = { ...app.me!, push_subscriptions: [] };
    await fireEvent.click(screen.getByRole('button', { name: 'Turn off here' }));
    await settle();
    expect(screen.getByText('Notifications are off in this browser.')).toBeTruthy();
    expect(document.body.textContent).not.toMatch(/this device|Your devices/);
  });
});
