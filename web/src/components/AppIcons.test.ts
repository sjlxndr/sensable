// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { fireEvent, render, screen } from '@testing-library/svelte';
import { beforeEach, expect, test, vi } from 'vitest';
import { ApiError } from '../lib/api';
import { app } from '../lib/state.svelte';
import type { Site, SiteIcons } from '../lib/types';
import AppIcons from './AppIcons.svelte';

const calls = vi.hoisted(() => ({
  send: vi.fn<(method: string, path: string, body?: unknown) => Promise<unknown>>(),
  draw: vi.fn(),
}));
vi.mock('../lib/api', async (actual) => ({
  ...(await actual<typeof import('../lib/api')>()),
  send: calls.send,
}));
// jsdom has no canvas: the drawing is stubbed here and checked in Chromium by the e2e run.
vi.mock('../lib/appIcons', async (actual) => ({
  ...(await actual<typeof import('../lib/appIcons')>()),
  drawIcons: calls.draw,
}));

const settle = () => new Promise((done) => setTimeout(done));

const BUILT_IN: SiteIcons = {
  source: 'built-in',
  urls: {
    icon_192: '/icons/icon-192.png',
    icon_512: '/icons/icon-512.png',
    maskable_512: '/icons/icon-maskable-512.png',
    apple_180: '/icons/apple-touch-icon.png',
  },
};
const UPLOADED: SiteIcons = {
  source: 'uploaded',
  urls: {
    icon_192: '/icons/site/icon_192-0000000000000001.png',
    icon_512: '/icons/site/icon_512-0000000000000002.png',
    maskable_512: '/icons/site/maskable_512-0000000000000003.png',
    apple_180: '/icons/site/apple_180-0000000000000004.png',
  },
};
const DRAWN = {
  icon_192: 'data:image/png;base64,QQ==',
  icon_512: 'data:image/png;base64,Qg==',
  maskable_512: 'data:image/png;base64,Qw==',
  apple_180: 'data:image/png;base64,RA==',
};
const bitmap = { width: 200, height: 100, close: vi.fn() };

beforeEach(() => {
  calls.send.mockReset().mockResolvedValue(UPLOADED);
  calls.draw.mockReset().mockReturnValue(DRAWN);
  vi.stubGlobal('createImageBitmap', vi.fn().mockResolvedValue(bitmap));
  app.site = { app_name: 'Sensable' } as unknown as Site;
});

const sources = () =>
  screen.getAllByRole('img').map((i) => [i.getAttribute('alt'), i.getAttribute('src')]);
const status = () => screen.getByRole('status');

async function pick(): Promise<void> {
  const file = new File(['x'], 'logo.png', { type: 'image/png' });
  await fireEvent.change(screen.getByLabelText('Image'), { target: { files: [file] } });
  await settle();
}

test('shows the icons in force, each named with its size, and says they are public', () => {
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  expect(sources()).toEqual([
    ['App icon, 192 by 192 pixels', '/icons/icon-192.png'],
    ['App icon, 512 by 512 pixels', '/icons/icon-512.png'],
    ['Maskable app icon, 512 by 512 pixels', '/icons/icon-maskable-512.png'],
    ['Apple touch icon, 180 by 180 pixels', '/icons/apple-touch-icon.png'],
  ]);
  expect(screen.getByRole('group', { name: 'App icon' }).textContent).toContain('signed in or not');
  expect(screen.getByRole('button', { name: 'Save app icon' })).toHaveProperty('disabled', true);
  expect(screen.queryByRole('button', { name: 'Use the built-in icon' })).toBeNull();
});

test('picking an image draws the four on the theme color and shows them unsaved', async () => {
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  expect(calls.draw).toHaveBeenCalledWith(bitmap, '#224466');
  expect(sources()).toEqual([
    ['New App icon, 192 by 192 pixels', DRAWN.icon_192],
    ['New App icon, 512 by 512 pixels', DRAWN.icon_512],
    ['New Maskable app icon, 512 by 512 pixels', DRAWN.maskable_512],
    ['New Apple touch icon, 180 by 180 pixels', DRAWN.apple_180],
  ]);
  expect(screen.getByText('New icon, not saved yet.')).toBeTruthy();
  expect(calls.send).not.toHaveBeenCalled();
});

test('Save sends the four as base64, announces it, and shows the URLs it answers', async () => {
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  await fireEvent.click(screen.getByRole('button', { name: 'Save app icon' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('PUT', '/site/icons', {
    icon_192: 'QQ==',
    icon_512: 'Qg==',
    maskable_512: 'Qw==',
    apple_180: 'RA==',
  });
  expect(status().textContent).toBe('App icon saved.');
  expect(sources().map(([, src]) => src)).toEqual(Object.values(UPLOADED.urls));
  expect(screen.getByRole('button', { name: 'Use the built-in icon' })).toBeTruthy();
});

test('a refusal is shown and the drawn icons stay to try again', async () => {
  calls.send.mockRejectedValue(new ApiError(422, 'icon_512 is over 512 KiB; pick a simpler image'));
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  await fireEvent.click(screen.getByRole('button', { name: 'Save app icon' }));
  await settle();
  expect(screen.getByRole('alert').textContent).toBe(
    'Not saved: icon_512 is over 512 KiB; pick a simpler image',
  );
  expect(status().textContent).toBe('');
  expect(sources()[0]![1]).toBe(DRAWN.icon_192);
});

test("a proxy's refusal, not the API's, shows as a failure to save", async () => {
  calls.send.mockRejectedValue(new ApiError(413, 'Request Entity Too Large'));
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  await fireEvent.click(screen.getByRole('button', { name: 'Save app icon' }));
  await settle();
  expect(screen.getByRole('alert').textContent).toBe('Not saved: Request Entity Too Large');
});

test('Use the built-in icon sends DELETE and announces it', async () => {
  calls.send.mockResolvedValue(BUILT_IN);
  render(AppIcons, { icons: UPLOADED, themeColor: '#224466' });
  await fireEvent.click(screen.getByRole('button', { name: 'Use the built-in icon' }));
  await settle();
  expect(calls.send).toHaveBeenCalledWith('DELETE', '/site/icons');
  expect(status().textContent).toBe('The built-in icon is back.');
  expect(sources().map(([, src]) => src)).toEqual(Object.values(BUILT_IN.urls));
  expect(screen.queryByRole('button', { name: 'Use the built-in icon' })).toBeNull();
});

test('a file the browser cannot read as an image is refused here, and nothing is sent', async () => {
  vi.stubGlobal('createImageBitmap', vi.fn().mockRejectedValue(new DOMException('bad')));
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  expect(screen.getByRole('alert').textContent).toContain('cannot read that file as an image');
  expect(screen.getByRole('button', { name: 'Save app icon' })).toHaveProperty('disabled', true);
  expect(calls.send).not.toHaveBeenCalled();
});

test("another admin's change, arriving as new icons, replaces what this admin saved", async () => {
  const theirs: SiteIcons = {
    source: 'uploaded',
    urls: {
      icon_192: '/icons/site/icon_192-00000000000000a1.png',
      icon_512: '/icons/site/icon_512-00000000000000a2.png',
      maskable_512: '/icons/site/maskable_512-00000000000000a3.png',
      apple_180: '/icons/site/apple_180-00000000000000a4.png',
    },
  };
  const { rerender } = render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  await fireEvent.click(screen.getByRole('button', { name: 'Save app icon' }));
  await settle();
  expect(sources().map(([, src]) => src)).toEqual(Object.values(UPLOADED.urls));
  await rerender({ icons: theirs, themeColor: '#224466' });
  expect(sources().map(([, src]) => src)).toEqual(Object.values(theirs.urls));
});

test('a drawing that fails is shown as an error, and the image is still released', async () => {
  calls.draw.mockImplementation(() => {
    throw new Error('no 2d context');
  });
  bitmap.close.mockClear();
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  expect(screen.getByRole('alert').textContent).toBe(
    'This browser could not draw the icons from that image.',
  );
  expect(bitmap.close).toHaveBeenCalledOnce();
  expect(screen.getByRole('button', { name: 'Save app icon' })).toHaveProperty('disabled', true);
});

test('a slower earlier pick does not replace a later one', async () => {
  let first!: (b: unknown) => void;
  const later = { width: 100, height: 100, close: vi.fn() };
  vi.stubGlobal(
    'createImageBitmap',
    vi
      .fn()
      .mockImplementationOnce(() => new Promise((done) => (first = done)))
      .mockResolvedValueOnce(later),
  );
  calls.draw.mockImplementation((image: unknown) =>
    image === later ? DRAWN : { ...DRAWN, icon_192: 'data:image/png;base64,T0xE' },
  );
  render(AppIcons, { icons: BUILT_IN, themeColor: '#224466' });
  await pick();
  await pick();
  first(bitmap);
  await settle();
  expect(sources()[0]![1]).toBe(DRAWN.icon_192);
  expect(bitmap.close).toHaveBeenCalled();
});
