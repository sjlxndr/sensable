// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { app } from '../../lib/state.svelte';
import { transportEntry } from '../../testing/transports';
import Pairing from './Pairing.svelte';
import { zigbee2mqtt } from './store.svelte';

const sent = vi.hoisted(() => [] as { method: string; path: string }[]);
vi.mock('../../lib/api', async (actual) => ({
  ...(await actual<typeof import('../../lib/api')>()),
  send: (method: string, path: string) => {
    sent.push({ method, path });
    return Promise.resolve(null);
  },
}));

const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  sent.length = 0;
  app.devices = {};
  zigbee2mqtt.joins = [];
});

// WCAG 2.2, 4.1.3: a live region is announced when its text changes after it is in the page, so
// the status line is there, empty, before opening joining fills it.
test('the status line is in the page before opening joining fills it', async () => {
  render(Pairing, {
    transport: transportEntry({
      kind: 'zigbee2mqtt',
      details: { permit_join: false, permit_join_end: null },
    }),
  });
  const lines = screen.queryAllByRole('status');
  await fireEvent.click(screen.getByRole('button', { name: 'Open joining' }));
  await settle();
  expect(sent).toEqual([{ method: 'POST', path: '/transports/zigbee2mqtt/permit-join' }]);
  expect(lines).toContain(screen.getByText('Joining is open. Put the device in pairing mode now.'));
});
