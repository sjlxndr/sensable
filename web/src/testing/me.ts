// SPDX-License-Identifier: Apache-2.0
import type { DisplayPrefs, Me, Prefs, PushPrefs } from '../lib/types';

/** A signed-in user as `/me` returns one: every preference at its default but those given. */
export function testMe(
  roles: string[],
  prefs: {
    units?: Prefs['units'];
    push?: Partial<PushPrefs>;
    display?: Partial<DisplayPrefs>;
  } = {},
): Me {
  return {
    email: 'a@example.com',
    roles,
    prefs: {
      units: prefs.units ?? null,
      push: {
        enabled: true,
        min_severity: 'warning',
        resolved: true,
        muted_rules: [],
        muted_locations: [],
        sticky_critical: true,
        ...prefs.push,
      },
      display: { theme: 'system', clock: null, range_hours: 24, ...prefs.display },
    },
    vapid_public_key: null,
    push_subscriptions: [],
  };
}
