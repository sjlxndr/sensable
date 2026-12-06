// SPDX-License-Identifier: Apache-2.0
// The chart kind's settings and its route's data (docs/specs/chart-panel.md); mirrors the API
// schemas in docs/api/openapi.json.
import type { Point } from '../../../lib/types';

/** A chart line as a panel holds it; `device` is an IEEE address, or the reference as written. */
export interface ChartLine {
  device: string;
  property: string;
  label: string | null;
  /** A palette color, 1 to 8; null for the color of the line's position. */
  color: number | null;
  available: boolean;
}

/** A shaded appliance; `name` is its device's designation name, null when it has none. */
export interface ChartShade {
  device: string;
  name: string | null;
  available: boolean;
}

/** A chart panel's `settings`. Unavailable lines and shade entries appear only for an admin. */
export interface ChartSettings {
  lines: ChartLine[];
  shade: ChartShade[];
}

export interface Interval {
  start: string;
  end: string;
  ongoing: boolean;
}

/** One line of GET /panels/{id}/chart: an available line, labeled and placed on an axis. */
export interface ChartSeries {
  device_id: string;
  property: string;
  label: string;
  color: number | null;
  unit: string | null;
  axis: 'left' | 'right';
  resolution: 'raw' | 'hour';
  items: Point[];
}

/** One shaded appliance of GET /panels/{id}/chart, with its running periods. */
export interface ChartShading {
  device_id: string;
  name: string;
  intervals: Interval[];
}

/** GET /panels/{id}/chart: available lines and shade entries only. */
export interface ChartData {
  panel_id: string;
  from: string;
  to: string;
  lines: ChartSeries[];
  shade: ChartShading[];
}
