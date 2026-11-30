// SPDX-License-Identifier: Apache-2.0
// The installed panel kinds: every folder under ./kinds/ (docs/specs/kind-add-ons.md). Adding a
// kind is adding its folder; nothing here names one.
import type { PanelKind } from './kind';

const found = import.meta.glob<{ default: PanelKind }>('./kinds/*/index.ts', { eager: true });

/** Each installed kind by its folder's name, in folder order; the editor offers the first. */
export const PANEL_KINDS: Record<string, PanelKind> = Object.fromEntries(
  Object.entries(found).map(([path, m]) => [path.split('/')[2]!, m.default]),
);
