// SPDX-License-Identifier: Apache-2.0
// The bottom navigation's items (docs/specs/admin-page.md).

export interface NavItem {
  href: string;
  label: string;
}

export function navItems(admin: boolean): NavItem[] {
  const items = [
    { href: '/', label: 'Home' },
    { href: '/alerts', label: 'Alerts' },
    { href: '/settings', label: 'Settings' },
  ];
  return admin ? [...items, { href: '/admin', label: 'Admin' }] : items;
}
