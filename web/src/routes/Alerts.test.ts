// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { render, screen, within } from '@testing-library/svelte';
import { expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Alert, AlertEvent, Site } from '../lib/types';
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

vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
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
