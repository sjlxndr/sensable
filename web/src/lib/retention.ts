// SPDX-License-Identifier: Apache-2.0
// Retention periods as the API writes them (`30d`, `36h`), docs/specs/units-retention.md.

const SECONDS = { s: 1, m: 60, h: 3600, d: 86400 } as const;
export const DAY = SECONDS.d;

/** A period's length in seconds. */
export function seconds(period: string): number {
  const m = /^(\d+(?:\.\d+)?)([smhd])$/.exec(period);
  if (!m) throw new Error(`not a period: ${period}`);
  return Number(m[1]) * SECONDS[m[2] as keyof typeof SECONDS];
}

/** Whole days, rounded down. */
export function wholeDays(period: string): number {
  return Math.floor(seconds(period) / DAY);
}

/** `20 days`, `1 day`, or the period as written when it is not a whole number of days. */
export function periodLabel(period: string): string {
  const s = seconds(period);
  if (s % DAY !== 0) return period;
  const n = s / DAY;
  return n === 1 ? '1 day' : `${n} days`;
}
