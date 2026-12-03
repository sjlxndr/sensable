// SPDX-License-Identifier: Apache-2.0
// Panels on locations and on the home page: grouping and ordering
// (docs/specs/location-panels.md, docs/specs/home-panels.md).
import type { Device, Location, Panel } from './types';

/** An available panel of an installed kind, so its kind can draw it from its settings. */
export type ShownPanel = Panel & { available: true; installed: true };

export function isShown(p: Panel): p is ShownPanel {
  return p.installed && p.available && p.settings !== null;
}

/** The panels of `location`, or the home page's for null, in the order the API listed them. */
export function panelsOf(panels: Panel[], location: string | null): Panel[] {
  return panels.filter((p) => p.placed && p.location_id === location);
}

export interface Group {
  /** Null for the devices without a location. */
  loc: Location | null;
  panels: Panel[];
  /** Empty when the location has panels, which the home page draws instead. */
  devices: Device[];
}

/**
 * The home page's groups below its home panels: each location in layout order holding panels
 * or devices, then the devices without a location. A location with any panel, shown or not,
 * gives its panels and no devices. Devices sort by label.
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
    if (shown.length) out.push({ loc, panels: shown, devices: [] });
    else if (here.length) out.push({ loc, panels: [], devices: here });
  }
  return out;
}
