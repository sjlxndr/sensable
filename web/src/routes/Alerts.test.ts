// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen, within } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Alert, AlertEvent, Me, Site } from '../lib/types';
import AlertsPage from './Alerts.svelte';

const event = (id: number, kind: AlertEvent['kind'], severity: AlertEvent['severity']) =>
  ({
    id,
    ts: '2026-12-05T08:00:00Z',
    rule_id: 'greenhouse-heat',
    device_id: '0xa4c1380000000001',
    kind,
    severity,
    title: { escalated: 'Greenhouse heat: now critical', resolved: 'Resolved: Greenhouse heat' }[
      kind as 'escalated' | 'resolved'
    ],
    body: 'Greenhouse sensor',
    value: 36,
  }) as AlertEvent;

const send = vi.hoisted(() => vi.fn());
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send,
  get: () =>
    Promise.resolve({
      items: [event(2, 'resolved', 'critical'), event(1, 'escalated', 'critical')],
      next_cursor: null,
    }),
}));

const settle = () => new Promise((done) => setTimeout(done));

test('active alerts show their level, and events their stored title and level', async () => {
  app.site = { timezone: 'UTC' } as Site;
  app.alerts = [
    {
      rule_id: 'greenhouse-heat',
      rule_name: 'Greenhouse heat',
      rule_kind: 'threshold',
      severity: 'warning',
      state: 'firing',
      since: '2026-12-05T07:00:00Z',
      device_id: '0xa4c1380000000001',
      device_label: 'Greenhouse sensor',
      location: null,
      property: 'temperature',
      value: 31,
    } as Alert,
  ];
  render(AlertsPage);
  await settle();
  const [active, history] = screen.getAllByRole('list') as [HTMLElement, HTMLElement];
  expect(within(active).getByText('warning').className).toContain('warn');
  const [resolved, escalated] = within(history).getAllByRole('listitem') as [
    HTMLElement,
    HTMLElement,
  ];
  expect(within(resolved).getByText('Resolved: Greenhouse heat')).toBeTruthy();
  expect(within(resolved).getByText('resolved')).toBeTruthy();
  expect(within(escalated).getByText('Greenhouse heat: now critical')).toBeTruthy();
  expect(within(escalated).getByText('critical').className).toContain('crit');
});

const firing = (over: Partial<Alert> = {}): Alert => ({
  rule_id: 'greenhouse-heat',
  rule_name: 'Greenhouse heat',
  rule_kind: 'threshold',
  severity: 'warning',
  state: 'firing',
  since: '2026-12-05T07:00:00Z',
  device_id: '0xa4c1380000000001',
  device_label: 'Greenhouse sensor',
  location: null,
  property: 'temperature',
  value: 31,
  acknowledged: null,
  ...over,
});
const as = (role: string) => {
  app.me = { roles: [role], prefs: { display: { clock: '24h' } } } as unknown as Me;
};

beforeEach(() => {
  send.mockReset();
  app.site = { timezone: 'UTC' } as Site;
  app.now = Date.now();
});

test('an operator acknowledges a firing alert for the chosen time; a viewer cannot', async () => {
  as('viewer');
  app.alerts = [firing()];
  const { unmount } = render(AlertsPage);
  await settle();
  expect(screen.queryByRole('button', { name: /^Acknowledge/ })).toBeNull();
  expect(screen.queryByRole('combobox', { name: /^For/ })).toBeNull();
  unmount();

  as('operator');
  app.alerts = [firing(), firing({ rule_id: 'other', state: 'pending' })];
  render(AlertsPage);
  await settle();
  const pick = screen.getByRole('combobox', { name: /^For/ }) as HTMLSelectElement;
  expect([...pick.options].map((o) => o.text)).toEqual([
    'until it clears',
    '1 hour',
    '4 hours',
    '1 day',
  ]);
  expect(screen.getAllByRole('button', { name: /^Acknowledge/ })).toHaveLength(1); // not pending
  let answer!: (a: Alert) => void;
  send.mockReturnValue(new Promise((res) => (answer = res)));
  await fireEvent.change(pick, { target: { value: '4h' } });
  await fireEvent.click(screen.getByRole('button', { name: /^Acknowledge/ }));
  expect(send).toHaveBeenCalledWith('POST', '/alerts/ack', {
    rule_id: 'greenhouse-heat',
    device_id: '0xa4c1380000000001',
    for: '4h',
  });
  await settle();
  expect(screen.queryByText(/^Acknowledged/)).toBeNull(); // not before the server confirms
  answer(firing({ acknowledged: { at: '2026-12-05T08:00:00Z', until: null, by: null } }));
  await settle();
  expect(screen.getByText(/^Acknowledged Dec/).textContent).toMatch(/^Acknowledged Dec 5, 2026/);
  expect(screen.getByRole('status').textContent).toBe(
    'Acknowledged Greenhouse heat on Greenhouse sensor.',
  );
  expect(document.activeElement).toBe(
    screen.getByRole('button', { name: /^Withdraw acknowledgement/ }),
  );
});

test('until it clears is sent as null', async () => {
  as('operator');
  app.alerts = [firing()];
  render(AlertsPage);
  await settle();
  send.mockResolvedValue(firing());
  const pick = screen.getByRole('combobox', { name: /^For/ });
  await fireEvent.change(pick, { target: { value: '1h' } });
  await fireEvent.change(pick, { target: { value: '' } });
  await fireEvent.click(screen.getByRole('button', { name: /^Acknowledge/ }));
  expect(send.mock.calls[0]![2]).toMatchObject({ for: null });
});

test('the acknowledged line names who and until when the API does', async () => {
  as('viewer');
  app.now = Date.parse('2026-12-05T10:00:00Z');
  app.alerts = [
    firing({
      acknowledged: {
        at: '2026-12-05T08:00:00Z',
        until: '2026-12-05T12:00:00Z',
        by: 'op@example.com',
      },
    }),
    firing({
      rule_id: 'b',
      acknowledged: { at: '2026-12-05T09:00:00Z', until: null, by: null },
    }),
  ];
  render(AlertsPage);
  await settle();
  const lines = screen
    .getAllByText(/^Acknowledged/)
    .map((e) => e.textContent!.replace(/\s+/g, ' '));
  expect(lines[0]).toMatch(
    /^Acknowledged Dec 5, 2026,? 08:00 by op@example\.com, until Dec 5, 2026,? 12:00$/,
  );
  expect(lines[1]).toMatch(/^Acknowledged Dec 5, 2026,? 09:00$/);
  expect(screen.queryByRole('button', { name: /^Withdraw/ })).toBeNull();
});

test('an operator withdraws an acknowledgement, and a refusal shows its reason', async () => {
  as('operator');
  app.alerts = [firing({ acknowledged: { at: '2026-12-05T08:00:00Z', until: null, by: null } })];
  const refresh = vi.spyOn(app, 'refreshAlerts').mockResolvedValue();
  render(AlertsPage);
  await settle();
  send.mockRejectedValueOnce(new ApiError(404, 'the alert is not acknowledged'));
  await fireEvent.click(screen.getByRole('button', { name: /^Withdraw acknowledgement/ }));
  await settle();
  expect(screen.getByRole('alert').textContent).toContain('the alert is not acknowledged');
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(screen.getByText(/^Acknowledged/)).toBeTruthy();
  send.mockResolvedValueOnce(undefined);
  await fireEvent.click(screen.getByRole('button', { name: /^Withdraw acknowledgement/ }));
  expect(send).toHaveBeenLastCalledWith('POST', '/alerts/unack', {
    rule_id: 'greenhouse-heat',
    device_id: '0xa4c1380000000001',
  });
  await settle();
  expect(screen.queryByText(/^Acknowledged/)).toBeNull();
  expect(screen.queryByRole('alert')).toBeNull();
  expect(document.activeElement).toBe(screen.getByRole('button', { name: /^Acknowledge/ }));
  expect(screen.getByRole('status').textContent).toBe(
    'Withdrew the acknowledgement of Greenhouse heat on Greenhouse sensor.',
  );
  refresh.mockRestore();
});

test('once until passes on the page clock, the alert shows as not acknowledged', async () => {
  as('operator');
  app.now = Date.parse('2026-12-05T11:59:00Z');
  app.alerts = [
    firing({
      acknowledged: { at: '2026-12-05T08:00:00Z', until: '2026-12-05T12:00:00Z', by: null },
    }),
  ];
  render(AlertsPage);
  await settle();
  expect(screen.getByText(/^Acknowledged/)).toBeTruthy();
  expect(screen.getByRole('button', { name: /^Withdraw acknowledgement/ })).toBeTruthy();

  app.now = Date.parse('2026-12-05T12:00:00Z'); // the clock tick, with no new fetch of /alerts
  await settle();
  expect(screen.queryByText(/^Acknowledged/)).toBeNull();
  expect(screen.queryByRole('button', { name: /^Withdraw/ })).toBeNull();
  expect(screen.getByRole('button', { name: /^Acknowledge/ })).toBeTruthy();
  expect(screen.getByRole('combobox', { name: /^For/ })).toBeTruthy();
});
