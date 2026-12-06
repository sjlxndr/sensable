// SPDX-License-Identifier: Apache-2.0
// The navigation's items (docs/specs/admin-page.md, docs/specs/devices-page.md).

export interface NavItem {
  href: string;
  label: string;
}

export function navItems(admin: boolean): NavItem[] {
  const items = [
    { href: '/', label: 'Home' },
    { href: '/devices', label: 'Devices' },
    { href: '/alerts', label: 'Alerts' },
    { href: '/settings', label: 'Settings' },
  ];
  return admin ? [...items, { href: '/admin', label: 'Admin' }] : items;
}
