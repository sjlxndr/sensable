// SPDX-License-Identifier: Apache-2.0
// What a transport's web folder exports (docs/specs/transports.md): the slots the core renders and
// the transport fills, and what it reads and hears for itself. The core imports no transport;
// `web/src/transport-registry.ts` finds them and `main.ts` hands them to the app.
import type { Component } from 'svelte';
import type { Device, Transport } from './types';

/**
 * A transport's web code. `web/src/transports/<kind>/index.ts` default-exports one, made with
 * `defineTransport`. The core renders a slot only while the transport is enabled, and each slot
 * only while the transport's entry has the capability named below.
 */
export interface TransportModule {
  /** The transport's kind, equal to its folder's name. */
  kind: string;
  /** A section of the Devices page, for admins, while the entry has `pairing` and the pairing
   * feature is on. Gets the transport's entry, which each `transport` event replaces. */
  DevicesSection?: Component<{ transport: Transport }>;
  /** Controls for one of its devices, for admins: on the device's page and in its Set up devices
   * panel, while the entry has `maintenance`. `outcome` is false where the Set up devices row
   * shows how a request ended. */
  DeviceAdmin?: Component<{ device: Device; outcome?: boolean }>;
  /** Inline content on one of its devices' Set up devices row. `announce` speaks through the
   * section's status region. */
  SetupStatus?: Component<{ device: Device; announce: (text: string) => Promise<void> }>;
  /** Whether the Set up devices section keeps a row for one of its devices that is set up. */
  holds?(deviceId: string): boolean;
  /** Live events it handles, by event name; each handler gets the event's parsed data. The core
   * calls them only while the transport is enabled. */
  events?: Record<string, (data: unknown) => void>;
  /** Reads what it keeps, once the site has loaded and on each reconnect of the live stream. Never
   * rejects: a failed read waits for the next. */
  load?(): Promise<void>;
}

export function defineTransport(transport: TransportModule): TransportModule {
  return transport;
}
