// SPDX-License-Identifier: Apache-2.0
// A throwaway transport for core tests, which never use an installed one
// (docs/specs/transports.md, criterion 11).
import { defineTransport } from '../lib/transport';
import type { Capability, Transport } from '../lib/types';
import ProbeDeviceAdmin from './ProbeDeviceAdmin.svelte';
import ProbeDevicesSection from './ProbeDevicesSection.svelte';
import ProbeSetupStatus from './ProbeSetupStatus.svelte';

export const CAPABILITIES: Capability[] = [
  'complete_list',
  'pairing',
  'rename',
  'remove',
  'maintenance',
  'raw_messages',
  'commands',
  'settings',
  'firmware',
];

/** The IDs of the devices the probe transport holds a Set up devices row for. */
export const probeHeld = new Set<string>();

export const probeTransport = defineTransport({
  kind: 'probe',
  DevicesSection: ProbeDevicesSection,
  DeviceAdmin: ProbeDeviceAdmin,
  SetupStatus: ProbeSetupStatus,
  holds: (deviceId) => probeHeld.has(deviceId),
});

/** An enabled transport's entry, as `GET /site` lists it: the probe, with every capability. */
export function transportEntry(over: Partial<Transport> = {}): Transport {
  return {
    kind: 'probe',
    title: 'Probe',
    experimental: false,
    capabilities: [...CAPABILITIES],
    connected: true,
    upstream: null,
    facts: [],
    details: {},
    ...over,
  };
}
