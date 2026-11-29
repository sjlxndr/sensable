// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { moveBy, parentChoices } from './locations';
import type { Location } from './types';

const loc = (id: string, parent: string | null = null): Location => ({ id, name: id, parent });

describe('moveBy', () => {
  test('swaps with the neighbor in the given direction', () => {
    expect(moveBy(['a', 'b', 'c'], 'b', -1)).toEqual(['b', 'a', 'c']);
    expect(moveBy(['a', 'b', 'c'], 'b', 1)).toEqual(['a', 'c', 'b']);
  });

  test('leaves the order alone at either end', () => {
    expect(moveBy(['a', 'b', 'c'], 'a', -1)).toEqual(['a', 'b', 'c']);
    expect(moveBy(['a', 'b', 'c'], 'c', 1)).toEqual(['a', 'b', 'c']);
  });

  test('does not change its input', () => {
    const ids = ['a', 'b'];
    moveBy(ids, 'b', -1);
    expect(ids).toEqual(['a', 'b']);
  });
});

describe('parentChoices', () => {
  const all = [
    loc('garden'),
    loc('greenhouse', 'garden'),
    loc('bench', 'greenhouse'),
    loc('porch'),
  ];

  test('leaves out the location itself and its descendants', () => {
    expect(parentChoices(all, 'greenhouse').map((l) => l.id)).toEqual(['garden', 'porch']);
    expect(parentChoices(all, 'garden').map((l) => l.id)).toEqual(['porch']);
  });

  test('offers every location for a new one', () => {
    expect(parentChoices(all, null).map((l) => l.id)).toEqual([
      'garden',
      'greenhouse',
      'bench',
      'porch',
    ]);
  });
});
