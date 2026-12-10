// SPDX-License-Identifier: Apache-2.0
import { describe, expect, it } from 'vitest';

import { resolveBuildRef } from './build-ref';

describe('resolveBuildRef', () => {
  it('returns the stamped value', () => {
    expect(resolveBuildRef('v1.2.3')).toBe('v1.2.3');
    expect(resolveBuildRef('v1.2.3-4-gabc1234')).toBe('v1.2.3-4-gabc1234');
  });

  it('trims surrounding whitespace', () => {
    expect(resolveBuildRef('  v1.2.3\n')).toBe('v1.2.3');
  });

  it('is "unknown" when unset, empty, or blank', () => {
    expect(resolveBuildRef(undefined)).toBe('unknown');
    expect(resolveBuildRef('')).toBe('unknown');
    expect(resolveBuildRef('   ')).toBe('unknown');
  });
});
