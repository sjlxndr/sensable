// SPDX-License-Identifier: Apache-2.0
// Firmware updates (docs/specs/firmware-updates.md): a device's status, the checks and updates
// Sensable tracks, and the texts the device page, its card and the status line show.

/** What a device says about its firmware (Behavior 1). */
export interface FirmwareStatus {
  state: 'current' | 'available' | 'scheduled' | 'updating';
  installed: string | null;
  available: string | null;
  /** 0 to 100, while updating. */
  progress: number | null;
  /** Seconds, while updating. */
  remaining: number | null;
  notes: string | null;
  source: string | null;
}

/** A check or an update Sensable sent (Behavior 11). */
export interface FirmwareRequest {
  id: string;
  device: string;
  action: 'check' | 'update';
  status: 'pending' | 'ok' | 'error' | 'unknown';
  created: string;
  deadline: string | null;
  ended: string | null;
  /** The transport's text for an `error`; the `firmware-request` event leaves it out. */
  error?: string | null;
  /** For a check that ended `ok`: whether an update was found; null when not said. */
  update_available: boolean | null;
}

/** The copy to keep: an ended one over a pending one, then one with error text, else the newer
 * (maintenance-tracking.md, Behavior 14). */
export function mergeRequest(
  held: FirmwareRequest | undefined,
  incoming: FirmwareRequest,
): FirmwareRequest {
  if (!held) return incoming;
  const heldEnded = held.status !== 'pending';
  const incomingEnded = incoming.status !== 'pending';
  if (heldEnded !== incomingEnded) return heldEnded ? held : incoming;
  if (held.error && !incoming.error) return held;
  return incoming;
}

/** A `GET /firmware/requests` read applied to what the page holds: only the listed remain. */
export function mergeRequests(
  held: Record<string, FirmwareRequest>,
  read: FirmwareRequest[],
): Record<string, FirmwareRequest> {
  const out: Record<string, FirmwareRequest> = {};
  for (const r of read) out[r.id] = mergeRequest(held[r.id], r);
  return out;
}

export function latestRequest(
  requests: Record<string, FirmwareRequest>,
  device: string,
): FirmwareRequest | undefined {
  let best: FirmwareRequest | undefined;
  for (const r of Object.values(requests)) {
    if (r.device !== device) continue;
    if (!best || Date.parse(r.created) > Date.parse(best.created)) best = r;
  }
  return best;
}

const percent = (p: number) => `${Math.round(p)}%`;

/** The state in words, on the device page (Behavior 20). */
export function stateText(s: FirmwareStatus): string {
  switch (s.state) {
    case 'current':
      return 'Up to date';
    case 'available':
      return 'Update available';
    case 'scheduled':
      return 'Update scheduled';
    case 'updating': {
      if (s.progress === null) return 'Updating';
      const left =
        s.remaining === null ? '' : `, about ${Math.max(1, Math.round(s.remaining / 60))} min left`;
      return `Updating: ${percent(s.progress)}${left}`;
    }
  }
}

/** The status pill's text, or null for none (Behavior 22). */
export function pillText(s: FirmwareStatus | null): string | null {
  if (!s || s.state === 'current') return null;
  if (s.state === 'updating')
    return s.progress === null ? 'Updating' : `Updating ${percent(s.progress)}`;
  return s.state === 'available' ? 'Update available' : 'Update scheduled';
}

/** The status line for the device's latest request (Behavior 21). */
export function statusLine(r: FirmwareRequest): string {
  const check = r.action === 'check';
  switch (r.status) {
    case 'pending':
      return check ? 'Checking for an update…' : 'Updating firmware…';
    case 'ok':
      if (!check) return 'Update finished';
      if (r.update_available === null) return 'Check finished';
      return r.update_available ? 'Check: update available' : 'Check: no update';
    case 'error':
      return r.error ? `Failed: ${r.error}` : 'Failed';
    case 'unknown':
      return check
        ? 'No answer: the device may be asleep. Wake it and try again.'
        : 'No answer within 3 hours: see the status above.';
  }
}

/** The question the update's confirmation asks, leaving out a version that is null. */
export function confirmText(label: string, s: FirmwareStatus): string {
  const from = s.installed === null ? '' : ` from ${s.installed}`;
  const to = s.available === null ? '' : ` to ${s.available}`;
  return (
    `Update the firmware of ${label}${from}${to}? It can take up to 100 minutes. A battery ` +
    'device must be woken just before. If the update fails, the device may need to be ' +
    'reflashed by hand.'
  );
}
