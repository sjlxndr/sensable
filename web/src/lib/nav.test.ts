// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { navItems } from './nav';

describe('the bottom navigation', () => {
  test('lists Admin after Settings for an admin', () => {
    expect(navItems(true)).toEqual([
      { href: '/', label: 'Home' },
      { href: '/alerts', label: 'Alerts' },
      { href: '/settings', label: 'Settings' },
      { href: '/admin', label: 'Admin' },
    ]);
  });

  test('lists no Admin for anyone else', () => {
    expect(navItems(false).map((n) => n.label)).toEqual(['Home', 'Alerts', 'Settings']);
  });
});
