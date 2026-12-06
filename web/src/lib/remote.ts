// SPDX-License-Identifier: Apache-2.0
// Settings stored on remote devices, changed through device control
// (docs/specs/remote-settings.md).
import { ago } from './format';

export type RemoteStatus =
  'pending' | 'applied' | 'not_confirmed' | 'replaced' | 'cancelled' | 'failed';

export interface RemoteRequest {
  id: string;
  device: string;
  key: string;
  value: unknown;
  status: RemoteStatus;
  sends: number;
  made_at: string;
  ended_at: string | null;
}

export interface RemoteSetting {
  key: string;
  label: string;
  type: 'number' | 'boolean' | 'choice';
  min: number | null;
  max: number | null;
  step: number | null;
  unit: string | null;
  choices: unknown[] | null;
  description: string | null;
  value: unknown;
  request: RemoteRequest | null;
}

export const requestKey = (device: string, key: string) => `${device} ${key}`;

/** The request to keep for one setting: the one made later; for the same one, the incoming
 * copy, unless it is a pending copy of one already ended. */
export function mergeRemote(
  held: RemoteRequest | undefined,
  incoming: RemoteRequest,
): RemoteRequest {
  if (!held) return incoming;
  if (held.id !== incoming.id) {
    return Date.parse(incoming.made_at) >= Date.parse(held.made_at) ? incoming : held;
  }
  if (held.status !== 'pending' && incoming.status === 'pending') return held;
  return incoming;
}

/** The status line for a setting's latest request; null for one the page does not show. */
export function remoteStatusLine(r: RemoteRequest, now: number): string | null {
  switch (r.status) {
    case 'pending':
      return (
        `Waiting for the device, sent ${ago(r.made_at, now)}` +
        (r.sends > 1 ? ` (${r.sends} sends)` : '')
      );
    case 'applied':
      return `Applied ${ago(r.ended_at, now)}`;
    case 'not_confirmed':
      return `Not confirmed; gave up ${ago(r.ended_at, now)}`;
    case 'cancelled':
      return `Cancelled ${ago(r.ended_at, now)}`;
    case 'failed':
      return `Could not be sent ${ago(r.ended_at, now)}`;
    case 'replaced':
      return null;
  }
}

/** A setting's value as the device last reported it, shown read-only. */
export function shownValue(s: RemoteSetting): string {
  if (s.value === null || s.value === undefined) return 'Not reported';
  if (s.type === 'boolean') return s.value ? 'On' : 'Off';
  if (s.type === 'number' && s.unit) return `${s.value} ${s.unit}`;
  return String(s.value);
}
