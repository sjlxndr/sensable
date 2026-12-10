// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { GRACE_MS, latestFor, mergeIntent, statusLine, type Intent } from './commands';
import { applyRead } from './reads';
import type { Property } from './types';

// The app's own name (docs/specs/app-name.md).
const NAME = 'Garden Sense';

const T0 = Date.parse('2026-12-03T10:00:00Z');

function intent(over: Partial<Intent> = {}): Intent {
  return {
    id: 'a',
    device: 'plug',
    property: 'state',
    value: 'ON',
    status: 'pending',
    sends: 1,
    max_sends: 3,
    created: new Date(T0).toISOString(),
    deadline: new Date(T0 + 15_000).toISOString(),
    ended: null,
    ...over,
  };
}

const STATE: Property = {
  property: 'state',
  source: 'self-description',
  type: 'binary',
  name: 'state',
  access: 7,
  writable: true,
  diagnostic: false,
  derived: false,
  value_on: 'ON',
  value_off: 'OFF',
};

describe('mergeIntent', () => {
  test('an ended copy wins over a pending one, whichever arrives last', () => {
    const ended = intent({ status: 'applied', deadline: null, ended: new Date(T0).toISOString() });
    expect(mergeIntent(ended, intent({ sends: 2 }))).toBe(ended);
    expect(mergeIntent(intent({ sends: 2 }), ended)).toBe(ended);
  });

  test('between pending copies, more sends wins', () => {
    const two = intent({ sends: 2 });
    expect(mergeIntent(two, intent())).toBe(two);
    expect(mergeIntent(intent(), two)).toBe(two);
  });

  test('with nothing held, the incoming copy is kept', () => {
    const one = intent();
    expect(mergeIntent(undefined, one)).toBe(one);
  });
});

describe('a read of the list', () => {
  test('keeps newer held copies and drops intents the server no longer lists', () => {
    const applied = intent({ status: 'applied', deadline: null, ended: 'x' });
    const held = { a: applied, gone: intent({ id: 'gone' }) };
    const read = [intent(), intent({ id: 'b' })];
    const out = applyRead(held, read, (it) => it.id, new Set(), mergeIntent);
    expect(Object.keys(out).sort()).toEqual(['a', 'b']);
    expect(out.a).toBe(applied);
  });
});

describe('latestFor', () => {
  test('picks the intent with the latest created for the device and property', () => {
    const older = intent({ id: 'old', status: 'replaced' });
    const newer = intent({ id: 'new', created: new Date(T0 + 1000).toISOString() });
    const other = intent({ id: 'x', property: 'led', created: new Date(T0 + 5000).toISOString() });
    expect(latestFor({ old: older, new: newer, x: other }, 'plug', 'state')?.id).toBe('new');
    expect(latestFor({ old: older }, 'other', 'state')).toBeUndefined();
  });
});

describe('statusLine', () => {
  test('pending names the direction and the send count out of max_sends', () => {
    expect(statusLine(intent({ sends: 2 }), STATE, T0, NAME)).toBe(
      'Turning on, waiting for the device (send 2 of 3).',
    );
    expect(statusLine(intent({ value: 'OFF', max_sends: 5 }), STATE, T0, NAME)).toBe(
      'Turning off, waiting for the device (send 1 of 5).',
    );
  });

  test('applied, not confirmed and replaced', () => {
    expect(statusLine(intent({ status: 'applied' }), STATE, T0, NAME)).toBe('Applied.');
    expect(statusLine(intent({ status: 'not_confirmed' }), STATE, T0, NAME)).toBe(
      'Not confirmed: the device did not report the new state. Check that it is powered and in ' +
        'range, then try again.',
    );
    expect(statusLine(intent({ status: 'replaced' }), STATE, T0, NAME)).toBeNull();
  });

  test('pending the grace or more past its deadline is "No word"', () => {
    const it = intent();
    const deadline = T0 + 15_000;
    expect(statusLine(it, STATE, deadline + GRACE_MS - 1, NAME)).toMatch(/^Turning on/);
    expect(statusLine(it, STATE, deadline + GRACE_MS, NAME)).toBe(
      'No word from Garden Sense on this command; reload the page to check.',
    );
  });
});
