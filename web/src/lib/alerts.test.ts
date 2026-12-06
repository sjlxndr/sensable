// SPDX-License-Identifier: Apache-2.0
// Acknowledging dismisses an alert outside the Alerts page (docs/specs/alerts-ack.md, Behavior 7).
import { expect, test } from 'vitest';
import { undismissed } from './alerts';
import type { Alert, AlertAck } from './types';

const NOW = Date.parse('2026-12-06T15:00:00Z');

const alert = (rule_id: string, over: Partial<Alert> = {}): Alert => ({
  rule_id,
  rule_name: rule_id,
  rule_kind: 'threshold',
  severity: 'warning',
  state: 'firing',
  since: '2026-12-06T14:00:00Z',
  device_id: '0xdev',
  device_label: 'Sensor',
  location: null,
  property: 'temperature',
  value: 30,
  acknowledged: null,
  ...over,
});

const ack = (until: string | null): AlertAck => ({ at: '2026-12-06T14:30:00Z', until, by: null });

test('an acknowledged alert is left out and the other counts', () => {
  const alerts = [alert('hot', { acknowledged: ack(null) }), alert('cold')];
  expect(undismissed(alerts, NOW).map((a) => a.rule_id)).toEqual(['cold']);
});

test('with every firing alert acknowledged, none is left', () => {
  const alerts = [
    alert('hot', { acknowledged: ack(null) }),
    alert('dry', { acknowledged: ack(null) }),
  ];
  expect(undismissed(alerts, NOW)).toEqual([]);
});

test('an acknowledgement whose until has passed no longer dismisses it', () => {
  const alerts = [
    alert('past', { acknowledged: ack('2026-12-06T14:59:00Z') }),
    alert('ahead', { acknowledged: ack('2026-12-06T16:00:00Z') }),
  ];
  expect(undismissed(alerts, NOW).map((a) => a.rule_id)).toEqual(['past']);
});

test('a pending alert is not counted', () => {
  expect(undismissed([alert('hot', { state: 'pending' })], NOW)).toEqual([]);
});
