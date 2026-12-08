// SPDX-License-Identifier: Apache-2.0
/** Permit join countdown and join progress (ADR-0015). */

/** A `pairing` event from the live stream. Every field but `type` is device-supplied. */
export interface PairingEvent {
  type: 'device_joined' | 'device_interview' | 'device_leave';
  /** The joined device's ID, `zigbee:<IEEE address>`. */
  device: string;
  friendly_name?: string;
  status?: string;
  supported?: boolean;
  model?: string;
  vendor?: string;
  description?: string;
}

export interface JoinEntry {
  device: string;
  name?: string;
  status: 'joined' | 'interviewing' | 'ready' | 'failed' | 'left';
  supported?: boolean;
  model?: string;
  vendor?: string;
}

/** Whole seconds until `end` (RFC 3339), rounded up; 0 when closed or already past. */
export function secondsLeft(end: string | null, now: number): number {
  if (!end) return 0;
  return Math.max(0, Math.ceil((Date.parse(end) - now) / 1000));
}

export function countdown(seconds: number): string {
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

const INTERVIEW: Record<string, JoinEntry['status']> = {
  started: 'interviewing',
  successful: 'ready',
  failed: 'failed',
};

/**
 * The join list after one event: newest device first, one entry per device. Only a join
 * starts an entry; a re-interview sends the same interview events for a device already joined.
 */
export function applyPairingEvent(list: JoinEntry[], ev: PairingEvent): JoinEntry[] {
  const i = list.findIndex((e) => e.device === ev.device);
  const prev = i >= 0 ? list[i] : undefined;
  let status: JoinEntry['status'] | undefined;
  if (ev.type === 'device_joined') status = 'joined';
  else if (ev.type === 'device_interview' && prev) status = INTERVIEW[ev.status ?? ''];
  else if (ev.type === 'device_leave' && prev) status = 'left';
  if (!status) return list;
  const next: JoinEntry = { ...prev, device: ev.device, status };
  if (ev.friendly_name) next.name = ev.friendly_name;
  if (ev.supported !== undefined) next.supported = ev.supported;
  if (ev.model) next.model = ev.model;
  if (ev.vendor) next.vendor = ev.vendor;
  if (prev) return list.map((e, j) => (j === i ? next : e));
  return [next, ...list];
}
