// SPDX-License-Identifier: Apache-2.0
// The chart editor's working settings, and the settings it writes back.
import { app } from '../../../lib/state.svelte';
import { writeSettings } from './chartPanel';
import { lineDevices, lineProperties } from './devices';
import type { ChartSettings } from './types';

/**
 * A line in the form. `held` is an unavailable line the panel holds: it is shown, sent back
 * as it was, and can only be removed.
 */
export interface FormLine {
  key: number;
  device: string;
  property: string;
  label: string;
  /** A palette color, 1 to 8; null for Automatic. */
  color: number | null;
  held: boolean;
}

export interface ChartWorking {
  lines: FormLine[];
  /** Devices to shade, in order. */
  shade: string[];
  /** Names of the shade entries the edited panel holds, for those no longer offered. */
  names: Record<string, string>;
}

let keys = 0;

/** A new line on the first device a line can draw from, and its first numeric property. */
export function newLine(): FormLine {
  const first = lineDevices(app.deviceList)[0];
  return {
    key: keys++,
    device: first?.id ?? '',
    property: first ? (lineProperties(first)[0]?.property ?? '') : '',
    label: '',
    color: null,
    held: false,
  };
}

export function empty(): ChartWorking {
  return { lines: [newLine()], shade: [], names: {} };
}

export function edit(settings: unknown): ChartWorking {
  const st = settings as ChartSettings;
  return {
    lines: st.lines.map((l) => ({
      key: keys++,
      device: l.device,
      property: l.property,
      label: l.label ?? '',
      color: l.color,
      held: !l.available,
    })),
    shade: st.shade.map((x) => x.device),
    names: Object.fromEntries(st.shade.map((x) => [x.device, x.name ?? x.device])),
  };
}

export function write(w: ChartWorking): ReturnType<typeof writeSettings> {
  return writeSettings({
    lines: w.lines.map((l) => ({
      device: l.device,
      property: l.property,
      label: l.label.trim() ? l.label : null,
      color: l.color,
      available: !l.held,
    })),
    shade: w.shade.map((d) => ({ device: d, name: null, available: true })),
  });
}
