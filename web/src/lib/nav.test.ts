// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { navItems } from './nav';

describe('the bottom navigation', () => {
  test('lists Devices after Home, and Admin after Settings for an admin', () => {
    // docs/specs/devices-page.md, criterion 1.
    expect(navItems(true)).toEqual([
      { href: '/', label: 'Home' },
      { href: '/devices', label: 'Devices' },
      { href: '/alerts', label: 'Alerts' },
      { href: '/settings', label: 'Settings' },
      { href: '/admin', label: 'Admin' },
    ]);
  });

  test('lists no Admin for anyone else', () => {
    expect(navItems(false).map((n) => n.label)).toEqual(['Home', 'Devices', 'Alerts', 'Settings']);
  });
});
