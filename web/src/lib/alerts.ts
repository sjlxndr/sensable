// SPDX-License-Identifier: Apache-2.0
import type { Alert } from './types';

/** The firing alerts the home page's banner, the device cards, the navigation badge and the
 * tab title count: an acknowledged one is dismissed there until its acknowledgement ends,
 * including once its `until` passes `now` (docs/specs/alerts-ack.md, Behavior 7). */
export function undismissed(alerts: Alert[], now: number): Alert[] {
  return alerts.filter(
    (a) =>
      a.state === 'firing' &&
      (a.acknowledged === null ||
        (a.acknowledged.until !== null && Date.parse(a.acknowledged.until) <= now)),
  );
}
