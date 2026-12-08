// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { applyPairingEvent, countdown, secondsLeft, type JoinEntry } from './pairing';

describe('permit join countdown', () => {
  const now = Date.parse('2026-11-28T12:00:00Z');

  test('counts whole seconds down to the end', () => {
    expect(secondsLeft('2026-11-28T12:02:00+00:00', now)).toBe(120);
    expect(secondsLeft('2026-11-28T12:00:00.400Z', now)).toBe(1);
  });

  test('is zero once the end has passed, or when joining is closed', () => {
    expect(secondsLeft('2026-11-28T11:59:00Z', now)).toBe(0);
    expect(secondsLeft(null, now)).toBe(0);
  });

  test('formats as minutes and seconds', () => {
    expect(countdown(254)).toBe('4:14');
    expect(countdown(60)).toBe('1:00');
    expect(countdown(9)).toBe('0:09');
  });
});

describe('join progress', () => {
  const ieee = '0x90fd9ffffe6494fc';
  const id = `zigbee:${ieee}`;

  test('follows one device from join to a successful interview', () => {
    let list: JoinEntry[] = [];
    list = applyPairingEvent(list, {
      type: 'device_joined',
      device: id,
      friendly_name: ieee,
    });
    expect(list).toEqual([{ device: id, name: ieee, status: 'joined' }]);
    list = applyPairingEvent(list, {
      type: 'device_interview',
      device: id,
      friendly_name: ieee,
      status: 'started',
    });
    expect(list[0]!.status).toBe('interviewing');
    list = applyPairingEvent(list, {
      type: 'device_interview',
      device: id,
      friendly_name: ieee,
      status: 'successful',
      supported: true,
      model: 'LED1624G9',
      vendor: 'IKEA',
    });
    expect(list).toEqual([
      {
        device: id,
        name: ieee,
        status: 'ready',
        supported: true,
        model: 'LED1624G9',
        vendor: 'IKEA',
      },
    ]);
  });

  test('records a failed interview and a device that left', () => {
    let list = applyPairingEvent([], { type: 'device_joined', device: id });
    list = applyPairingEvent(list, {
      type: 'device_interview',
      device: id,
      status: 'failed',
    });
    expect(list).toEqual([{ device: id, status: 'failed' }]);
    list = applyPairingEvent(list, { type: 'device_leave', device: id });
    expect(list[0]!.status).toBe('left');
  });

  test('puts the newest device first and keeps others', () => {
    let list = applyPairingEvent([], { type: 'device_joined', device: 'a' });
    list = applyPairingEvent(list, { type: 'device_joined', device: 'b' });
    expect(list.map((e) => e.device)).toEqual(['b', 'a']);
    list = applyPairingEvent(list, {
      type: 'device_interview',
      device: 'a',
      status: 'started',
    });
    expect(list.map((e) => e.device)).toEqual(['b', 'a']);
  });

  test('ignores a leave for a device that did not join this session', () => {
    expect(applyPairingEvent([], { type: 'device_leave', device: id })).toEqual([]);
  });

  // A re-interview from the device page or Zigbee2MQTT sends the same events as a join's.
  test.each(['started', 'successful', 'failed'])(
    'ignores an interview (%s) of a device that did not join this session',
    (status) => {
      const list = applyPairingEvent([], { type: 'device_interview', device: id, status });
      expect(list).toEqual([]);
      const other: JoinEntry[] = [{ device: 'b', status: 'joined' }];
      expect(applyPairingEvent(other, { type: 'device_interview', device: id, status })).toBe(
        other,
      );
    },
  );
});
