// SPDX-License-Identifier: Apache-2.0
// Re-interviews and reconfigures Sensable tracks until Zigbee2MQTT answers
// (docs/specs/maintenance-tracking.md).

export interface MaintenanceRequest {
  id: string;
  device: string;
  action: 'interview' | 'configure';
  status: 'pending' | 'ok' | 'error' | 'unknown';
  created: string;
  /** When Sensable stops waiting for the answer, while pending. */
  deadline: string | null;
  ended: string | null;
  /** Zigbee2MQTT's text for an `error`; the `maintenance` event leaves it out. */
  error?: string | null;
}

/** How long past a request's deadline the page still shows it as pending. */
export const GRACE_MS = 5_000;

const noWord = (name: string) => `No word from ${name} on this request; reload the page to check.`;

const ASLEEP =
  'it may still be working on it, so wait before trying again. A battery device may be ' +
  'asleep: press its button just before you try.';

/** The copy to keep: an ended one over a pending one, then one with error text, else the newer. */
export function mergeRequest(
  held: MaintenanceRequest | undefined,
  incoming: MaintenanceRequest,
): MaintenanceRequest {
  if (!held) return incoming;
  const heldEnded = held.status !== 'pending';
  const incomingEnded = incoming.status !== 'pending';
  if (heldEnded !== incomingEnded) return heldEnded ? held : incoming;
  if (held.error && !incoming.error) return held;
  return incoming;
}

/** A `GET /transports/zigbee2mqtt/maintenance` read applied to what the page holds: only the listed requests remain. */
export function mergeRequests(
  held: Record<string, MaintenanceRequest>,
  read: MaintenanceRequest[],
): Record<string, MaintenanceRequest> {
  const out: Record<string, MaintenanceRequest> = {};
  for (const r of read) out[r.id] = mergeRequest(held[r.id], r);
  return out;
}

export function latestRequest(
  requests: Record<string, MaintenanceRequest>,
  device: string,
): MaintenanceRequest | undefined {
  let best: MaintenanceRequest | undefined;
  for (const r of Object.values(requests)) {
    if (r.device !== device) continue;
    if (!best || Date.parse(r.created) > Date.parse(best.created)) best = r;
  }
  return best;
}

/** Whether a pending request is at least the grace past its deadline at `now`. */
export function stale(r: MaintenanceRequest, now: number): boolean {
  return r.status === 'pending' && !!r.deadline && now >= Date.parse(r.deadline) + GRACE_MS;
}

/** The line on the request's row in the Set up devices panel. */
export function rowLine(r: MaintenanceRequest, now: number, name: string): string {
  const interview = r.action === 'interview';
  switch (r.status) {
    case 'pending':
      if (stale(r, now)) return noWord(name);
      return interview ? 'Re-interviewing…' : 'Reconfiguring…';
    case 'ok':
      return interview ? 'Re-interviewed.' : 'Reconfigured.';
    case 'error': {
      const what = interview ? 'Re-interview failed' : 'Reconfigure failed';
      return r.error ? `${what}: Zigbee2MQTT: ${r.error}` : `${what}.`;
    }
    case 'unknown':
      return `No answer from Zigbee2MQTT; ${ASLEEP}`;
  }
}

/** The device page's status line for the request, or null while it is pending. */
export function outcomeLine(r: MaintenanceRequest, label: string): string | null {
  const interview = r.action === 'interview';
  switch (r.status) {
    case 'pending':
      return null;
    case 'ok':
      return `${interview ? 'Re-interviewed' : 'Reconfigured'} ${label}.`;
    case 'error': {
      const what = `${interview ? 'Re-interview' : 'Reconfigure'} of ${label} failed`;
      return r.error ? `${what}: Zigbee2MQTT: ${r.error}` : `${what}.`;
    }
    case 'unknown':
      return (
        `No answer from Zigbee2MQTT to the ${interview ? 're-interview' : 'reconfigure'} of ` +
        `${label}; ${ASLEEP}`
      );
  }
}
