// SPDX-License-Identifier: Apache-2.0
// Panels on locations: grouping, ordering and summary text (docs/specs/location-panels.md).
import type { CyclesSettings, CyclesSummary, Device, Location, Panel } from './types';

/** A panel whose device is available, so its data can be drawn. */
export type ShownPanel = Panel & { available: true; settings: CyclesSettings };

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

/** Whole minutes as `2 h 10 m`, `45 m` or `0 m`. */
export function minutes(seconds: number): string {
  const m = Math.floor(Math.round(seconds) / 60);
  return m < 60 ? `${m} m` : `${Math.floor(m / 60)} h ${m % 60} m`;
}

function parts(d: Date, tz: string): Record<string, string> {
  const fmt = new Intl.DateTimeFormat('en-US', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    weekday: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
  });
  return Object.fromEntries(fmt.formatToParts(d).map((p) => [p.type, p.value]));
}

/** `14:02` today in `tz`, or `Tue 21:40` for an earlier day. */
export function sinceText(since: Date, now: Date, tz: string): string {
  const s = parts(since, tz);
  const n = parts(now, tz);
  const time = `${s.hour}:${s.minute}`;
  const today = s.year === n.year && s.month === n.month && s.day === n.day;
  return today ? time : `${s.weekday} ${time}`;
}

/** What a dashboard summary line shows; `unavailable` when the panel's device is unavailable. */
export type SummaryState =
  | { state: 'loading' }
  | { state: 'failed' }
  | { state: 'unavailable' }
  | { state: 'loaded'; summary: CyclesSummary };

/** A cycles panel's one-line summary, for example "Heater: on now, since 14:02 · 4 times today, 2 h 10 m". */
export function summaryLine(title: string, s: SummaryState, now: Date, tz: string): string {
  if (s.state === 'loading') return `${title}: loading…`;
  if (s.state === 'failed') return `${title}: could not load`;
  if (s.state === 'unavailable') return `${title}: device unavailable`;
  const x = s.summary;
  if (x.on === null) return `${title}: no recent reading`;
  let state: string;
  if (x.since === null) state = x.on ? 'on' : 'off';
  else {
    const at = sinceText(new Date(x.since), now, tz);
    state = x.on ? `on now, since ${at}` : `off since ${at}`;
  }
  const times = `${x.today_starts} time${x.today_starts === 1 ? '' : 's'} today`;
  return `${title}: ${state} · ${times}, ${minutes(x.today_on_seconds)}`;
}
