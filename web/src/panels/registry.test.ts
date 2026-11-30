// SPDX-License-Identifier: Apache-2.0
import { expect, test } from 'vitest';
import { PANEL_KINDS } from './registry';

// Every file in a kind's folder, listed without importing it, so a folder that lacks an
// index.ts still counts as a folder.
const folders = [
  ...new Set(Object.keys(import.meta.glob('./kinds/*/**')).map((f) => f.split('/')[2]!)),
].sort();

test('holds exactly the folders under kinds/, each under its own kind', () => {
  expect(Object.keys(PANEL_KINDS).sort()).toEqual(folders);
  for (const folder of folders) expect(PANEL_KINDS[folder]?.kind).toBe(folder);
});
