// SPDX-License-Identifier: Apache-2.0
import type { Location } from './types';

/** The order with `id` swapped with its neighbor `by` places away; unchanged at either end. */
export function moveBy(ids: string[], id: string, by: -1 | 1): string[] {
  const i = ids.indexOf(id);
  const j = i + by;
  if (i < 0 || j < 0 || j >= ids.length) return [...ids];
  const out = [...ids];
  [out[i], out[j]] = [out[j]!, out[i]!];
  return out;
}

/** Locations that may be `id`'s parent: all but itself and its descendants (all for a new one). */
export function parentChoices(all: Location[], id: string | null): Location[] {
  if (id === null) return all;
  const parent = new Map(all.map((l) => [l.id, l.parent]));
  const under = (l: Location): boolean => {
    const seen = new Set<string>();
    for (let p: string | null = l.id; p && !seen.has(p); p = parent.get(p) ?? null) {
      if (p === id) return true;
      seen.add(p);
    }
    return false;
  };
  return all.filter((l) => !under(l));
}
