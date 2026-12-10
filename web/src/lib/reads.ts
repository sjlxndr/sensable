// SPDX-License-Identifier: Apache-2.0
// A list the page reads whole and also changes an item at a time, by live event or from a
// request's answer: a read sent before a change and answered after it keeps the change
// (docs/specs/reads-and-live-events.md).

/** The keys of the items changed since each read in flight was sent. */
export class Changes {
  private inFlight = new Set<Set<string>>();

  /** The page changed an item outside a read. */
  note(key: string): void {
    for (const changed of this.inFlight) changed.add(key);
  }

  /** A read was sent: the set fills with the keys changed from now until `end`. */
  begin(): Set<string> {
    const changed = new Set<string>();
    this.inFlight.add(changed);
    return changed;
  }

  end(changed: Set<string>): void {
    this.inFlight.delete(changed);
  }

  /** Sends a read, then applies its answer with the keys changed while it was in flight. */
  async read<T>(
    fetch: () => Promise<T>,
    apply: (answer: T, changed: ReadonlySet<string>) => void,
  ): Promise<void> {
    const changed = this.begin();
    try {
      apply(await fetch(), changed);
    } finally {
      this.end(changed);
    }
  }
}

/**
 * A whole-list read applied to what the page holds. A listed item merges by the list's rule, the
 * page's copy taken as the newer where it changed during the read; an unlisted item stays only if
 * it changed during the read.
 */
export function applyRead<T>(
  held: Record<string, T>,
  read: T[],
  keyOf: (item: T) => string,
  changed: ReadonlySet<string>,
  merge: (held: T | undefined, incoming: T) => T,
): Record<string, T> {
  const out: Record<string, T> = {};
  for (const r of read) {
    const k = keyOf(r);
    const h = held[k];
    out[k] = h && changed.has(k) ? merge(r, h) : merge(h, r);
  }
  for (const k of changed) {
    const h = held[k];
    if (h && !(k in out)) out[k] = h;
  }
  return out;
}
