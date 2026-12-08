// SPDX-License-Identifier: Apache-2.0
// The Zigbee2MQTT transport's web code (docs/specs/transports.md, "Zigbee2MQTT-only features"):
// the pairing card, re-interview and reconfigure, and their live events.
import { defineTransport } from '../../lib/transport';
import DeviceMaintenance from './DeviceMaintenance.svelte';
import { latestRequest, type MaintenanceRequest } from './maintenance';
import Pairing from './Pairing.svelte';
import type { PairingEvent } from './pairing';
import SetupStatus from './SetupStatus.svelte';
import { zigbee2mqtt } from './store.svelte';

export default defineTransport({
  kind: 'zigbee2mqtt',
  DevicesSection: Pairing,
  DeviceAdmin: DeviceMaintenance,
  SetupStatus,
  // A set-up device keeps its row while a re-interview or reconfigure of it is held.
  holds: (deviceId) => !!latestRequest(zigbee2mqtt.maintenance, deviceId),
  events: {
    maintenance: (data) => zigbee2mqtt.onMaintenance(data as MaintenanceRequest),
    pairing: (data) => zigbee2mqtt.onPairing(data as PairingEvent),
  },
  load: () => zigbee2mqtt.load(),
});
