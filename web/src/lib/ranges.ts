// SPDX-License-Identifier: Apache-2.0

/** The time ranges a page's charts and panels offer, in hours: `short` on the range buttons,
 * which fit one line on a phone, and `label` as their accessible name and elsewhere. Each
 * `short` begins its `label`, so the visible text is part of the name (WCAG 2.5.3). */
export const RANGES = [
  { h: 6, short: '6 h', label: '6 hours' },
  { h: 24, short: '24 h', label: '24 hours' },
  { h: 24 * 7, short: '7 d', label: '7 days' },
  { h: 24 * 30, short: '30 d', label: '30 days' },
  { h: 24 * 365, short: '1 y', label: '1 year' },
];

/** The range before the user's own has loaded, as the API's default. */
export const DEFAULT_RANGE_HOURS = 24;
