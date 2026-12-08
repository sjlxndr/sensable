// SPDX-License-Identifier: Apache-2.0
// Device commands Sensable tracks until applied (docs/specs/command-tracking.md).
import type { Property } from './types';

export interface Intent {
  id: string;
  device: string;
  property: string;
  value: unknown;
  status: 'pending' | 'applied' | 'not_confirmed' | 'replaced';
  sends: number;
  max_sends: number;
  created: string;
  /** When the current wait ends, while pending. */
  deadline: string | null;
  ended: string | null;
}

/** How long past an intent's deadline the page still shows it as pending. */
export const GRACE_MS = 5_000;

const noWord = (name: string) => `No word from ${name} on this command; reload the page to check.`;

/** The copy to keep of one intent: an ended one over a pending one, then the one with more sends. */
export function mergeIntent(held: Intent | undefined, incoming: Intent): Intent {
  if (!held) return incoming;
  const heldEnded = held.status !== 'pending';
  const incomingEnded = incoming.status !== 'pending';
  if (heldEnded !== incomingEnded) return heldEnded ? held : incoming;
  return held.sends > incoming.sends ? held : incoming;
}

/** A `GET /commands` read applied to what the page holds: only the listed intents remain. */
export function mergeList(held: Record<string, Intent>, read: Intent[]): Record<string, Intent> {
  const out: Record<string, Intent> = {};
  for (const it of read) out[it.id] = mergeIntent(held[it.id], it);
  return out;
}

export function latestFor(
  intents: Record<string, Intent>,
  device: string,
  property: string,
): Intent | undefined {
  let best: Intent | undefined;
  for (const it of Object.values(intents)) {
    if (it.device !== device || it.property !== property) continue;
    if (!best || Date.parse(it.created) > Date.parse(best.created)) best = it;
  }
  return best;
}

/** Whether a pending intent is at least the grace past its deadline at `now`. */
export function stale(it: Intent, now: number): boolean {
  return it.status === 'pending' && !!it.deadline && now >= Date.parse(it.deadline) + GRACE_MS;
}

/** The status line for a binary control's latest intent, or null when it shows nothing. */
export function statusLine(it: Intent, p: Property, now: number, name: string): string | null {
  switch (it.status) {
    case 'pending':
      if (stale(it, now)) return noWord(name);
      return (
        `Turning ${it.value === p.value_on ? 'on' : 'off'}, waiting for the device ` +
        `(send ${it.sends} of ${it.max_sends}).`
      );
    case 'applied':
      return 'Applied.';
    case 'not_confirmed':
      return (
        'Not confirmed: the device did not report the new state. Check that it is powered and ' +
        'in range, then try again.'
      );
    case 'replaced':
      return null;
  }
}
