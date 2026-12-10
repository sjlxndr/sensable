// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The firmware status pill (docs/specs/firmware-updates.md, Behavior 22).
import { render } from '@testing-library/svelte';
import { expect, test } from 'vitest';
import type { FirmwareStatus } from '../lib/firmware';
import FirmwarePill from './FirmwarePill.svelte';

const fw = (over: Partial<FirmwareStatus> = {}): FirmwareStatus => ({
  state: 'available',
  installed: '1',
  available: '2',
  progress: null,
  remaining: null,
  notes: null,
  source: null,
  ...over,
});

test.each([
  [fw(), 'Update available'],
  [fw({ state: 'scheduled' }), 'Update scheduled'],
  [fw({ state: 'updating', progress: 37 }), 'Updating 37%'],
  [fw({ state: 'updating' }), 'Updating'],
])('an info pill for %o', (firmware, text) => {
  const { container } = render(FirmwarePill, { firmware });
  const pill = container.querySelector('.badge.info');
  expect(pill?.textContent?.trim()).toBe(text);
});

test.each([[fw({ state: 'current' })], [null]])('nothing for %o', (firmware) => {
  const { container } = render(FirmwarePill, { firmware });
  expect(container.querySelector('.badge')).toBeNull();
});

test('with href it is a link to that place, named by its text', () => {
  const { getByRole } = render(FirmwarePill, { firmware: fw(), href: '#fw' });
  const link = getByRole('link', { name: 'Update available' });
  expect(link.getAttribute('href')).toBe('#fw');
  expect(link.classList.contains('badge')).toBe(true);
  expect(link.classList.contains('info')).toBe(true);
});

test('without href it is plain text, so it can sit inside a card that is a link', () => {
  const { container, queryByRole } = render(FirmwarePill, { firmware: fw() });
  expect(queryByRole('link')).toBeNull();
  expect(container.querySelector('span.badge.info')).not.toBeNull();
});
