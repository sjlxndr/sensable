// SPDX-License-Identifier: Apache-2.0
// What the Zigbee2MQTT transport's web code keeps: re-interviews and reconfigures for an admin
// (docs/specs/maintenance-tracking.md), and the devices seen joining (ADR-0015).
import { get } from '../../lib/api';
import { app } from '../../lib/state.svelte';
import { mergeRequest, mergeRequests, type MaintenanceRequest } from './maintenance';
import { applyPairingEvent, type JoinEntry, type PairingEvent } from './pairing';

class Zigbee2mqttStore {
  /** Re-interviews and reconfigures by id, for an admin. */
  maintenance = $state<Record<string, MaintenanceRequest>>({});
  /** Devices seen joining since the page loaded, newest first. */
  joins = $state<JoinEntry[]>([]);

  /** Only an admin may read them; anyone else is refused. */
  async load(): Promise<void> {
    if (!app.has('admin')) return;
    try {
      this.maintenance = mergeRequests(
        this.maintenance,
        await get<MaintenanceRequest[]>('/transports/zigbee2mqtt/maintenance'),
      );
    } catch {
      /* the next reconnect or deadline read will retry */
    }
  }

  /** A `maintenance` live event. */
  onMaintenance(r: MaintenanceRequest): void {
    if (!app.has('admin')) return;
    this.maintenance[r.id] = mergeRequest(this.maintenance[r.id], r);
    // The event leaves out the error text; the list carries it.
    if (r.status === 'error') void this.load();
  }

  /** A `pairing` live event. */
  onPairing(ev: PairingEvent): void {
    this.joins = applyPairingEvent(this.joins, ev);
  }
}

export const zigbee2mqtt = new Zigbee2mqttStore();
