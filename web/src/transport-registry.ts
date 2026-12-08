// SPDX-License-Identifier: Apache-2.0
// The installed transports' web code: every folder under ./transports/ (docs/specs/transports.md).
// Adding a transport is adding its folder; nothing here names one. Only main.ts imports this, and
// hands it to the app; the rest of the core reads it there.
import type { TransportModule } from './lib/transport';

const found = import.meta.glob<{ default: TransportModule }>('./transports/*/index.ts', {
  eager: true,
});

/** Each installed transport by its folder's name. */
export const TRANSPORTS: Record<string, TransportModule> = Object.fromEntries(
  Object.entries(found).map(([path, m]) => [path.split('/')[2]!, m.default]),
);
