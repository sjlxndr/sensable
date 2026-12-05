// SPDX-License-Identifier: Apache-2.0
// docs/specs/user-prefs.md, acceptance criterion 12
import { expect, test } from 'vitest';
import openapi from '../../../docs/api/openapi.json';
import { RANGES } from './ranges';

test('the ranges offered are the ranges the API stores', () => {
  const display = openapi.components.schemas.DisplayPrefs.properties.range_hours;
  expect([...display.enum].sort((a, b) => a - b)).toEqual(RANGES.map((r) => r.h));
});
