// SPDX-License-Identifier: Apache-2.0
// Panels on locations: grouping and ordering (docs/specs/location-panels.md).
import type { ChartSettings, Device, Location, Panel } from './types';

/** A panel with an available line, so its data can be drawn. */
export type ShownPanel = Panel & { available: true; settings: ChartSettings };

export function isShown(p: Panel): p is ShownPanel {
  return p.available && p.settings !== null;
}

/** The panels of `location`, in the order the API listed them. */
export function panelsOf(panels: Panel[], location: string): Panel[] {
  return panels.filter((p) => p.placed && p.location_id === location);
}

export interface Group {
  /** Null for the devices without a location. */
  loc: Location | null;
  panels: Panel[];
  devices: Device[];
}

/**
 * The dashboard's groups: each location in layout order holding panels or devices, then the
 * devices without a location. Devices sort by label.
 */
export function dashboardGroups(
  locations: Location[],
  devices: Device[],
  panels: Panel[],
): Group[] {
  const out: Group[] = [];
  for (const loc of [...locations, null]) {
    const here = devices
      .filter((d) => (d.location?.id ?? null) === (loc?.id ?? null))
      .sort((a, b) => a.label.localeCompare(b.label));
    const shown = loc ? panelsOf(panels, loc.id) : [];
    if (here.length || shown.length) out.push({ loc, panels: shown, devices: here });
  }
  return out;
}
