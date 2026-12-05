// SPDX-License-Identifier: Apache-2.0
// docs/specs/user-prefs.md, rule 5
import { describe, expect, test } from 'vitest';
import { notificationOptions } from './notification';

const base = { title: 'Too hot', body: 'Greenhouse', tag: 'hot|a', url: '/devices/a' };

describe('the notification a push shows', () => {
  test('stays until dismissed when the message asks', () => {
    const o = notificationOptions({ ...base, severity: 'critical', require_interaction: true });
    expect(o.requireInteraction).toBe(true);
  });

  test('does not when the message says not to, whatever the severity', () => {
    const o = notificationOptions({ ...base, severity: 'critical', require_interaction: false });
    expect(o.requireInteraction).toBe(false);
  });

  test('does not when the message leaves it out', () => {
    expect(notificationOptions({ ...base, severity: 'critical' }).requireInteraction).toBe(false);
  });

  test('keeps the body, tag, icons and link', () => {
    expect(notificationOptions({ ...base, severity: 'warning' })).toEqual({
      body: 'Greenhouse',
      tag: 'hot|a',
      icon: '/icons/icon-192.png',
      badge: '/icons/badge-72.png',
      data: { url: '/devices/a' },
      requireInteraction: false,
    });
  });
});
