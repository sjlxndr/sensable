// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { expect, test, vi } from 'vitest';
import type { Device, DeviceName } from '../lib/types';
import RenameDevice from './RenameDevice.svelte';

const NAME: DeviceName = {
  name: 'greenhouse_th',
  name_refs: ['devices.greenhouse_th', 'alert rule Greenhouse heat'],
  id_label: null,
};
const answer = vi.hoisted(() => ({ name: null as DeviceName | null }));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => Promise.resolve(answer.name ?? NAME),
}));

const settle = () => new Promise((done) => setTimeout(done));

test('the references a rename breaks include alert rules, under a line naming both', async () => {
  const device = { id: '0xa4c1380000000001', friendly_name: 'greenhouse_th' } as Device;
  render(RenameDevice, { device });
  await fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
  await settle();
  const banner = document.querySelector('.banner.warn')!;
  expect(banner.querySelector('strong')!.textContent!.replace(/\s+/g, ' ').trim()).toBe(
    'These config/sensable.yaml entries and alert rules use the current name and will stop matching:',
  );
  expect([...banner.querySelectorAll('li')].map((li) => li.textContent)).toEqual(NAME.name_refs);
});

test('names the label Sensable shows after the rename, and nothing about where it is set', async () => {
  answer.name = { ...NAME, id_label: 'Greenhouse sensor' };
  const device = { id: '0xa4c1380000000001', friendly_name: 'greenhouse_th' } as Device;
  render(RenameDevice, { device });
  await fireEvent.click(screen.getByRole('button', { name: 'Rename' }));
  await settle();
  const said = screen
    .getByText(/After the rename/)
    .textContent!.replace(/\s+/g, ' ')
    .trim();
  expect(said).toBe('After the rename, Sensable shows this device as Greenhouse sensor.');
  answer.name = null;
});
