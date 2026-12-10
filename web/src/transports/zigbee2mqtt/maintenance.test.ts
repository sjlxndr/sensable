// SPDX-License-Identifier: Apache-2.0
// docs/specs/maintenance-tracking.md, Behavior 14 to 17.
import { describe, expect, test } from 'vitest';
import { applyRead } from '../../lib/reads';
import {
  latestRequest,
  mergeRequest,
  outcomeLine,
  rowLine,
  type MaintenanceRequest,
} from './maintenance';

const T0 = Date.parse('2026-12-03T10:00:00Z');

const req = (over: Partial<MaintenanceRequest> = {}): MaintenanceRequest => ({
  id: 'm1',
  device: 'plug',
  action: 'interview',
  status: 'pending',
  created: '2026-12-03T10:00:00Z',
  deadline: '2026-12-03T10:10:00Z',
  ended: null,
  error: null,
  ...over,
});
const ended = (status: 'ok' | 'error' | 'unknown', over: Partial<MaintenanceRequest> = {}) =>
  req({ status, deadline: null, ended: '2026-12-03T10:00:02Z', ...over });

/** An event's copy: the `maintenance` event carries no `error` field. */
const event = (r: MaintenanceRequest): MaintenanceRequest => {
  const copy: Partial<MaintenanceRequest> = { ...r };
  delete copy.error;
  return copy as MaintenanceRequest;
};

describe('merging two copies of one request', () => {
  test('an ended copy wins over a pending one, whichever arrives first', () => {
    expect(mergeRequest(ended('ok'), req()).status).toBe('ok');
    expect(mergeRequest(req(), ended('ok')).status).toBe('ok');
  });

  test('a copy with error text wins over one without, whichever arrives first', () => {
    const read = ended('error', { error: 'Interview failed' });
    expect(mergeRequest(read, event(ended('error'))).error).toBe('Interview failed');
    expect(mergeRequest(event(ended('error')), read).error).toBe('Interview failed');
  });

  test('otherwise the newer copy replaces the held one', () => {
    const newer = req({ deadline: '2026-12-03T10:11:00Z' });
    expect(mergeRequest(req(), newer)).toBe(newer);
    expect(mergeRequest(undefined, newer)).toBe(newer);
  });

  // docs/specs/reads-and-live-events.md, Behavior 4.
  test("a read keeps a changed request's ending and adds the error text only it carries", () => {
    const held = { m1: ended('error') };
    const read = [ended('error', { error: 'Interview failed' })];
    const out = applyRead(held, read, (r) => r.id, new Set(['m1']), mergeRequest);
    expect(out.m1).toMatchObject({ status: 'error', error: 'Interview failed' });
  });

  test('a read with nothing changed meanwhile keeps only the requests it lists', () => {
    const held = { m1: req(), m2: req({ id: 'm2' }) };
    const out = applyRead(held, [ended('ok')], (r) => r.id, new Set(), mergeRequest);
    expect(Object.keys(out)).toEqual(['m1']);
    expect(out.m1!.status).toBe('ok');
  });
});

describe("a device's request", () => {
  test('is the held one with the latest created', () => {
    const all = {
      a: req({ id: 'a', created: '2026-12-03T10:00:00Z' }),
      b: req({ id: 'b', created: '2026-12-03T10:05:00Z', action: 'configure' }),
      c: req({ id: 'c', device: 'other', created: '2026-12-03T10:09:00Z' }),
    };
    expect(latestRequest(all, 'plug')?.id).toBe('b');
    expect(latestRequest(all, 'nobody')).toBeUndefined();
  });
});

const UNKNOWN_ROW =
  'No answer from Zigbee2MQTT; it may still be working on it, so wait before trying again. ' +
  'A battery device may be asleep: press its button just before you try.';
// The app's own name (docs/specs/app-name.md).
const NAME = 'Garden Sense';
const NO_WORD = 'No word from Garden Sense on this request; reload the page to check.';

describe("the Set up devices row's line", () => {
  test.each([
    [req(), 'Re-interviewing…'],
    [req({ action: 'configure' }), 'Reconfiguring…'],
    [ended('ok'), 'Re-interviewed.'],
    [ended('ok', { action: 'configure' }), 'Reconfigured.'],
    [ended('error', { error: 'Boom' }), 'Re-interview failed: Zigbee2MQTT: Boom'],
    [
      ended('error', { action: 'configure', error: 'Boom' }),
      'Reconfigure failed: Zigbee2MQTT: Boom',
    ],
    [event(ended('error')), 'Re-interview failed.'],
    [event(ended('error', { action: 'configure' })), 'Reconfigure failed.'],
    [ended('unknown'), UNKNOWN_ROW],
  ])('%o reads %s', (r, line) => {
    expect(rowLine(r, T0, NAME)).toBe(line);
  });

  test('a pending request 5 s or more past its deadline has no word from Sensable', () => {
    const deadline = Date.parse(req().deadline!);
    expect(rowLine(req(), deadline + 4_999, NAME)).toBe('Re-interviewing…');
    expect(rowLine(req(), deadline + 5_000, NAME)).toBe(NO_WORD);
  });
});

describe("the device page's status line", () => {
  test.each([
    [ended('ok'), 'Re-interviewed Greenhouse outlet.'],
    [ended('ok', { action: 'configure' }), 'Reconfigured Greenhouse outlet.'],
    [
      ended('error', { error: 'Boom' }),
      'Re-interview of Greenhouse outlet failed: Zigbee2MQTT: Boom',
    ],
    [
      ended('error', { action: 'configure', error: 'Boom' }),
      'Reconfigure of Greenhouse outlet failed: Zigbee2MQTT: Boom',
    ],
    [event(ended('error')), 'Re-interview of Greenhouse outlet failed.'],
    [
      ended('unknown'),
      'No answer from Zigbee2MQTT to the re-interview of Greenhouse outlet; it may still be ' +
        'working on it, so wait before trying again. A battery device may be asleep: press its ' +
        'button just before you try.',
    ],
    [
      ended('unknown', { action: 'configure' }),
      'No answer from Zigbee2MQTT to the reconfigure of Greenhouse outlet; it may still be ' +
        'working on it, so wait before trying again. A battery device may be asleep: press its ' +
        'button just before you try.',
    ],
  ])('%o reads %s', (r, line) => {
    expect(outcomeLine(r, 'Greenhouse outlet')).toBe(line);
  });

  test('shows nothing for a pending request', () => {
    expect(outcomeLine(req(), 'Greenhouse outlet')).toBeNull();
  });
});
