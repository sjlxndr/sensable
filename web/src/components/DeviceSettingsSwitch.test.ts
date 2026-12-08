// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { DeviceSettingsImport, Site } from '../lib/types';
import DeviceSettingsSwitch from './DeviceSettingsSwitch.svelte';

const preview = vi.hoisted(() => ({ value: null as DeviceSettingsImport | null }));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  get: () => Promise.resolve(preview.value),
}));

const settle = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  // jsdom has no modal dialogs; the dialog's content is in the page either way.
  HTMLDialogElement.prototype.showModal = function (this: HTMLDialogElement) {
    this.open = true;
  };
  app.site = { device_settings_source: 'config' } as unknown as Site;
  preview.value = {
    devices: 2,
    panels: 1,
    unresolved: [],
    unresolved_optional: ['panels.temps.settings.lines.1'],
    invalid: [],
  };
});

test('names the panels copied without some of their entries', async () => {
  render(DeviceSettingsSwitch);
  await fireEvent.click(screen.getByRole('button', { name: 'Manage device settings in Sensable' }));
  await settle();
  const text = document.querySelector('dialog')!.textContent!.replace(/\s+/g, ' ');
  expect(text).toContain(
    'These panels are copied without these entries, because their device is unknown or hidden: ' +
      'panels.temps.settings.lines.1',
  );
});
