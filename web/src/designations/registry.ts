// SPDX-License-Identifier: Apache-2.0
// The installed designation types: every folder under ./types/ (docs/specs/kind-add-ons.md).
// Adding a type is adding its folder; nothing here names one.
import type { DesignationType } from './kind';

const found = import.meta.glob<{ default: DesignationType }>('./types/*/index.ts', {
  eager: true,
});

/** Each installed type by its folder's name, in folder order; the editor offers the first. */
export const DESIGNATION_TYPES: Record<string, DesignationType> = Object.fromEntries(
  Object.entries(found).map(([path, m]) => [path.split('/')[2]!, m.default]),
);
