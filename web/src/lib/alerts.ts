// SPDX-License-Identifier: Apache-2.0
import type { Alert, AlertAck } from './types';

/** The alert's acknowledgement while it is in force on the page's clock, `now`; null once its
 * `until` has passed, before `/alerts` is fetched again (docs/specs/alerts-ack.md, Behavior 7). */
export function ackInForce(a: Alert, now: number): AlertAck | null {
  const k = a.acknowledged;
  return k && (k.until === null || Date.parse(k.until) > now) ? k : null;
}

/** The firing alerts the home page's banner, the device cards, the navigation badge and the
 * tab title count: an acknowledged one is dismissed there while its acknowledgement is in force
 * (docs/specs/alerts-ack.md, Behavior 7). */
export function undismissed(alerts: Alert[], now: number): Alert[] {
  return alerts.filter((a) => a.state === 'firing' && ackInForce(a, now) === null);
}
