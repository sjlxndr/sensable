// SPDX-License-Identifier: Apache-2.0
// docs/specs/reads-and-live-events.md, Behaviors 2 to 5.
import { describe, expect, test } from 'vitest';
import { applyRead, Changes } from './reads';

type Item = { id: string; v: number };
const item = (id: string, v = 0): Item => ({ id, v });
const byId = (i: Item) => i.id;
// The incoming copy always wins, so which copy a test finds shows which one was taken as newer.
const incoming = (_held: Item | undefined, next: Item) => next;

describe('applyRead', () => {
  test("a listed item nothing changed during the read takes the read's copy", () => {
    const out = applyRead({ a: item('a', 1) }, [item('a', 2)], byId, new Set(), incoming);
    expect(out).toEqual({ a: item('a', 2) });
  });

  test("a listed item changed during the read keeps the page's copy as the newer", () => {
    const out = applyRead({ a: item('a', 3) }, [item('a', 2)], byId, new Set(['a']), incoming);
    expect(out).toEqual({ a: item('a', 3) });
  });

  test('both copies go through the list rule', () => {
    const larger = (held: Item | undefined, next: Item) =>
      item(next.id, Math.max(held?.v ?? 0, next.v));
    expect(applyRead({ a: item('a', 5) }, [item('a', 2)], byId, new Set(), larger).a!.v).toBe(5);
    expect(applyRead({ a: item('a', 1) }, [item('a', 4)], byId, new Set(['a']), larger).a!.v).toBe(
      4,
    );
  });

  test('an unlisted item changed during the read stays; any other unlisted item is dropped', () => {
    const held = { a: item('a'), b: item('b'), c: item('c') };
    const out = applyRead(held, [item('a')], byId, new Set(['b']), incoming);
    expect(Object.keys(out)).toEqual(['a', 'b']);
  });

  test("a changed item the page no longer holds takes the read's copy", () => {
    const out = applyRead({}, [item('a', 2)], byId, new Set(['a']), incoming);
    expect(out).toEqual({ a: item('a', 2) });
  });
});

describe('Changes', () => {
  test('a read sees the changes made after it was sent, and not those before', () => {
    const changes = new Changes();
    changes.note('before');
    const read = changes.begin();
    changes.note('during');
    expect([...read]).toEqual(['during']);
    changes.end(read);
    changes.note('after');
    expect([...read]).toEqual(['during']);
  });

  test('overlapping reads each see the changes made after their own send', () => {
    const changes = new Changes();
    const first = changes.begin();
    changes.note('a');
    const second = changes.begin();
    changes.note('b');
    changes.end(first);
    changes.note('c');
    expect([...first]).toEqual(['a', 'b']);
    expect([...second]).toEqual(['b', 'c']);
  });

  test('read applies its answer with the changes made while it was in flight', async () => {
    const changes = new Changes();
    let answer!: (v: Item[]) => void;
    const seen: [Item[], string[]][] = [];
    const read = changes.read(
      () => new Promise<Item[]>((done) => (answer = done)),
      (list, changed) => void seen.push([list, [...changed]]),
    );
    changes.note('a');
    answer([item('b')]);
    await read;
    expect(seen).toEqual([[[item('b')], ['a']]]);
  });

  test('a read that fails no longer sees changes made after it', async () => {
    const changes = new Changes();
    // Inspected directly: a failed read has no answer through which to show what it saw.
    const inFlight = (changes as unknown as { inFlight: Set<Set<string>> }).inFlight;
    const read = changes.read(
      () => Promise.reject(new Error('down')),
      () => undefined,
    );
    expect(inFlight.size).toBe(1);
    await expect(read).rejects.toThrow('down');
    expect(inFlight.size).toBe(0);
  });
});
