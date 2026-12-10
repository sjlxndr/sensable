// SPDX-License-Identifier: Apache-2.0
// docs/specs/firmware-updates.md, Behaviors 12, 20, 21 and 22: what the web keeps of each
// request, and the texts it shows.
import { describe, expect, test } from 'vitest';
import { applyRead } from './reads';
import {
  confirmText,
  latestRequest,
  mergeRequest,
  pillText,
  stateText,
  statusLine,
  type FirmwareRequest,
  type FirmwareStatus,
} from './firmware';

const status = (over: Partial<FirmwareStatus> = {}): FirmwareStatus => ({
  state: 'available',
  installed: '4101',
  available: '4103',
  progress: null,
  remaining: null,
  notes: null,
  source: null,
  ...over,
});

const request = (over: Partial<FirmwareRequest> = {}): FirmwareRequest => ({
  id: 'f1',
  device: 'd',
  action: 'check',
  status: 'pending',
  created: '2026-12-09T10:00:00Z',
  deadline: '2026-12-09T10:10:00Z',
  ended: null,
  update_available: null,
  ...over,
});
const ended = (s: 'ok' | 'error' | 'unknown', over: Partial<FirmwareRequest> = {}) =>
  request({ status: s, deadline: null, ended: '2026-12-09T10:00:05Z', ...over });

describe('merging, as maintenance-tracking.md Behavior 14 has it', () => {
  test('an ended copy wins over a pending one, whichever arrives last', () => {
    expect(mergeRequest(ended('ok'), request()).status).toBe('ok');
    expect(mergeRequest(request(), ended('ok')).status).toBe('ok');
  });
  test('then one with error text wins over one without', () => {
    const withText = ended('error', { error: 'boom' });
    const without = ended('error');
    expect(mergeRequest(withText, without).error).toBe('boom');
    expect(mergeRequest(without, withText).error).toBe('boom');
  });
  test('else the newer copy', () => {
    const a = ended('ok', { update_available: true });
    const b = ended('ok', { update_available: false });
    expect(mergeRequest(a, b).update_available).toBe(false);
    expect(mergeRequest(undefined, a)).toBe(a);
  });
  // docs/specs/reads-and-live-events.md, Behavior 4.
  test("a read keeps a changed request's ending and adds the error text only it carries", () => {
    const held = { f1: ended('error') };
    const read = [ended('error', { error: 'no answer' })];
    const out = applyRead(held, read, (r) => r.id, new Set(['f1']), mergeRequest);
    expect(out.f1).toMatchObject({ status: 'error', error: 'no answer' });
  });
  test('a read with nothing changed meanwhile keeps only what it lists', () => {
    const held = { f1: request(), f2: request({ id: 'f2' }) };
    const out = applyRead(held, [ended('ok')], (r) => r.id, new Set(), mergeRequest);
    expect(Object.keys(out)).toEqual(['f1']);
    expect(out.f1!.status).toBe('ok');
  });
  test('the latest request for a device is the newest created', () => {
    const rs = {
      a: request({ id: 'a', created: '2026-12-09T10:00:00Z' }),
      b: request({ id: 'b', created: '2026-12-09T11:00:00Z' }),
      c: request({ id: 'c', device: 'other', created: '2026-12-09T12:00:00Z' }),
    };
    expect(latestRequest(rs, 'd')?.id).toBe('b');
    expect(latestRequest(rs, 'nobody')).toBeUndefined();
  });
});

describe('the state in words (Behavior 20)', () => {
  test.each([
    [status({ state: 'current' }), 'Up to date'],
    [status(), 'Update available'],
    [status({ state: 'scheduled' }), 'Update scheduled'],
    [
      status({ state: 'updating', progress: 37.4, remaining: 240 }),
      'Updating: 37%, about 4 min left',
    ],
    [status({ state: 'updating', progress: 37.4 }), 'Updating: 37%'],
    [status({ state: 'updating' }), 'Updating'],
  ])('%o reads %s', (s, text) => {
    expect(stateText(s)).toBe(text);
  });
});

describe('the status pill (Behavior 22)', () => {
  test.each([
    [status(), 'Update available'],
    [status({ state: 'scheduled' }), 'Update scheduled'],
    [status({ state: 'updating', progress: 37.4 }), 'Updating 37%'],
    [status({ state: 'updating' }), 'Updating'],
    [status({ state: 'current' }), null],
    [null, null],
  ])('%o reads %s', (s, text) => {
    expect(pillText(s)).toBe(text);
  });
});

describe('the status line (Behavior 21)', () => {
  test.each([
    [request(), 'Checking for an update…'],
    [request({ action: 'update' }), 'Updating firmware…'],
    [ended('ok', { update_available: true }), 'Check: update available'],
    [ended('ok', { update_available: false }), 'Check: no update'],
    [ended('ok'), 'Check finished'],
    [ended('ok', { action: 'update' }), 'Update finished'],
    [ended('error'), 'Failed'],
    [ended('error', { error: 'Device didn’t respond' }), 'Failed: Device didn’t respond'],
    [ended('unknown'), 'No answer: the device may be asleep. Wake it and try again.'],
    [ended('unknown', { action: 'update' }), 'No answer within 3 hours: see the status above.'],
  ])('%o reads %s', (r, text) => {
    expect(statusLine(r)).toBe(text);
  });
});

describe('the confirmation (Behavior 21)', () => {
  const tail =
    ' It can take up to 100 minutes. A battery device must be woken just before. If the update ' +
    'fails, the device may need to be reflashed by hand.';
  test('names both versions', () => {
    expect(confirmText('Plug', status())).toBe(
      `Update the firmware of Plug from 4101 to 4103?${tail}`,
    );
  });
  test('leaves out a version that is null', () => {
    expect(confirmText('Plug', status({ installed: null }))).toBe(
      `Update the firmware of Plug to 4103?${tail}`,
    );
    expect(confirmText('Plug', status({ available: null }))).toBe(
      `Update the firmware of Plug from 4101?${tail}`,
    );
    expect(confirmText('Plug', status({ installed: null, available: null }))).toBe(
      `Update the firmware of Plug?${tail}`,
    );
  });
});
