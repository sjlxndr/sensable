// SPDX-License-Identifier: Apache-2.0
import { expect, test } from 'vitest';
import { DESIGNATION_TYPES } from './registry';

// Every file in a type's folder, listed without importing it, so a folder that lacks an
// index.ts still counts as a folder.
const folders = [
  ...new Set(Object.keys(import.meta.glob('./types/*/**')).map((f) => f.split('/')[2]!)),
].sort();

test('holds exactly the folders under types/, each under its own type', () => {
  expect(Object.keys(DESIGNATION_TYPES).sort()).toEqual(folders);
  for (const folder of folders) expect(DESIGNATION_TYPES[folder]?.kind).toBe(folder);
});
