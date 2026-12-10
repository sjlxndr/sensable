// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The sticky build-ref stamp (version tag or commit hash) in the lower-right corner.
import { render, screen } from '@testing-library/svelte';
import { expect, test } from 'vitest';

import VersionStamp from './VersionStamp.svelte';

test('shows the build ref it is given', () => {
  render(VersionStamp, { props: { ref: 'v9.9.9-2-gdeadbee' } });
  expect(screen.getByText('v9.9.9-2-gdeadbee')).toBeTruthy();
});

test('carries the build-ref class the sticky style hangs on', () => {
  render(VersionStamp, { props: { ref: 'abc1234' } });
  expect(screen.getByText('abc1234').classList.contains('build-ref')).toBe(true);
});
