// SPDX-License-Identifier: Apache-2.0
import { expect, test } from 'vitest';
import { mergeRemote, remoteStatusLine, shownValue, type RemoteRequest } from './remote';

const NOW = Date.parse('2026-12-06T12:00:00Z');

function req(over: Partial<RemoteRequest> = {}): RemoteRequest {
  return {
    id: 'a',
    device: 'd',
    key: 'k',
    value: 1,
    status: 'pending',
    sends: 1,
    made_at: '2026-12-06T11:59:50Z',
    ended_at: null,
    ...over,
  };
}

test('of two requests, the one made later is kept', () => {
  const older = req({ id: 'a', made_at: '2026-12-06T11:00:00Z' });
  const newer = req({ id: 'b', made_at: '2026-12-06T11:30:00Z' });
  expect(mergeRemote(older, newer)).toBe(newer);
  // A late event for the replaced request does not take the line back.
  expect(mergeRemote(newer, { ...older, status: 'replaced' })).toBe(newer);
});

test('an ended copy is not undone by a pending one', () => {
  const applied = req({ status: 'applied', ended_at: '2026-12-06T11:59:55Z' });
  expect(mergeRemote(applied, req())).toBe(applied);
  const sent = req({ sends: 2 });
  expect(mergeRemote(req(), sent)).toBe(sent);
});

test('status lines', () => {
  expect(remoteStatusLine(req(), NOW)).toBe('Waiting for the device, sent just now');
  expect(remoteStatusLine(req({ sends: 3 }), NOW)).toBe(
    'Waiting for the device, sent just now (3 sends)',
  );
  const ended = { ended_at: '2026-12-06T11:50:00Z' };
  expect(remoteStatusLine(req({ status: 'applied', ...ended }), NOW)).toBe(
    'Applied 10 minutes ago',
  );
  expect(remoteStatusLine(req({ status: 'not_confirmed', ...ended }), NOW)).toBe(
    'Not confirmed; gave up 10 minutes ago',
  );
  expect(remoteStatusLine(req({ status: 'cancelled', ...ended }), NOW)).toBe(
    'Cancelled 10 minutes ago',
  );
  expect(remoteStatusLine(req({ status: 'failed', ...ended }), NOW)).toBe(
    'Could not be sent 10 minutes ago',
  );
  expect(remoteStatusLine(req({ status: 'replaced' }), NOW)).toBeNull();
});

test('values shown read-only', () => {
  const base = {
    key: 'k',
    label: 'K',
    min: null,
    max: null,
    step: null,
    unit: null,
    choices: null,
    description: null,
    request: null,
  };
  expect(shownValue({ ...base, type: 'boolean', value: true })).toBe('On');
  expect(shownValue({ ...base, type: 'number', value: 1.5, unit: '°C' })).toBe('1.5 °C');
  expect(shownValue({ ...base, type: 'choice', value: 'celsius' })).toBe('celsius');
  expect(shownValue({ ...base, type: 'choice', value: null })).toBe('Not reported');
});
