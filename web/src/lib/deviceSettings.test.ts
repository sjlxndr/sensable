// SPDX-License-Identifier: Apache-2.0
import { describe, expect, test } from 'vitest';
import { ApiError } from './api';
import { propertyText, refusal } from './deviceSettings';
import type { Property } from './types';

const prop = (property: string, type: Property['type'], unit?: string): Property => ({
  property,
  source: 'self-description',
  type,
  name: property,
  unit,
  access: 1,
  writable: false,
  diagnostic: false,
  derived: false,
});

describe('propertyText', () => {
  test('adds the unit when there is one', () => {
    expect(propertyText(prop('power', 'numeric', 'W'))).toBe('Power (W)');
    expect(propertyText(prop('state', 'binary'))).toBe('State');
  });
});

describe('refusal', () => {
  test('answers the detail of an API refusal', () => {
    expect(refusal(new ApiError(422, 'title must not be empty'))).toBe('title must not be empty');
  });

  test('names the fields of a validation refusal', () => {
    const body = {
      detail: 'request validation failed',
      errors: [{ loc: ['body', 'above'], msg: 'Input should be a valid number' }],
    };
    expect(refusal(new ApiError(422, 'request validation failed', body))).toBe(
      'above: Input should be a valid number',
    );
  });

  test('answers other errors as text', () => {
    expect(refusal(new Error('boom'))).toBe('Error: boom');
  });
});
