// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The home page's banner, the navigation badge and the tab title leave out an acknowledged
// alert (docs/specs/alerts-ack.md, Behavior 7).
import { render, screen } from '@testing-library/svelte';
import { flushSync } from 'svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
// The theme follows the system's color scheme, read when the modules load.
vi.hoisted(() => {
  globalThis.matchMedia = () =>
    Object.assign(new EventTarget(), {
      matches: false,
      media: '(prefers-color-scheme: dark)',
    }) as unknown as MediaQueryList;
});

// The pages' reads never answer: these tests look at the frame around them.
vi.mock('./lib/api', async (actual) => ({
  ...(await actual<typeof import('./lib/api')>()),
  get: () => new Promise(() => {}),
}));

import App from './App.svelte';
import { router } from './lib/router.svelte';
import { app } from './lib/state.svelte';
import type { Alert, AlertAck, Site } from './lib/types';
import { transportEntry } from './testing/transports';

const NOW = Date.parse('2026-12-06T15:00:00Z');

const alert = (rule_name: string, acknowledged: AlertAck | null): Alert => ({
  rule_id: rule_name.toLowerCase(),
  rule_name,
  rule_kind: 'threshold',
  severity: 'warning',
  state: 'firing',
  since: '2026-12-06T14:00:00Z',
  device_id: '0xdev',
  device_label: 'Sensor',
  location: null,
  property: 'temperature',
  value: 30,
  acknowledged,
});
const ack = (until: string | null): AlertAck => ({ at: '2026-12-06T14:30:00Z', until, by: null });

const banner = () => document.querySelector('a.banner');
const badge = () => screen.queryByLabelText(/active$/);

beforeEach(() => {
  // index.html's tags that the site's branding fills in.
  document.head.replaceChildren(
    ...['description', 'theme-color'].map((name) =>
      Object.assign(document.createElement('meta'), { name, content: '' }),
    ),
    Object.assign(document.createElement('link'), { rel: 'apple-touch-icon', href: '' }),
  );
  app.site = {
    name: 'Test Site',
    locations: [],
    transports: [transportEntry()],
    branding: { description: 'x', theme_color: '#0f1416' },
    apple_touch_icon: '/icons/apple-touch-icon.png',
  } as unknown as Site;
  app.me = null;
  app.panels = [];
  app.now = NOW;
});

afterEach(() => {
  app.alerts = [];
  app.site = null;
});

test('one alert acknowledged and one not: each counts only the other', () => {
  app.alerts = [alert('Hot', ack(null)), alert('Cold', null)];
  render(App);
  expect(banner()!.textContent).toContain('1 active alert');
  expect(banner()!.textContent).toContain('Cold');
  expect(banner()!.textContent).not.toContain('Hot');
  expect(badge()!.textContent!.trim()).toBe('1');
  expect(document.title).toBe('(1) Test Site');
});

test('every firing alert acknowledged: no banner, no badge, no count in the title', () => {
  app.alerts = [alert('Hot', ack(null)), alert('Cold', ack(null))];
  render(App);
  expect(banner()).toBeNull();
  expect(badge()).toBeNull();
  expect(document.title).toBe('Test Site');
});

test("the page's Apple touch icon follows the site's, and changes with it", () => {
  const link = () => document.head.querySelector('link[rel="apple-touch-icon"]')!;
  render(App);
  expect(link().getAttribute('href')).toBe('/icons/apple-touch-icon.png');
  app.site = { ...app.site!, apple_touch_icon: '/icons/site/apple_180-0123456789abcdef.png' };
  flushSync();
  expect(link().getAttribute('href')).toBe('/icons/site/apple_180-0123456789abcdef.png');
});

test('past its until on the page clock, the alert counts again without a new fetch', () => {
  app.alerts = [alert('Hot', ack('2026-12-06T15:10:00Z'))];
  render(App);
  expect(banner()).toBeNull();
  app.now = Date.parse('2026-12-06T15:10:30Z');
  flushSync();
  expect(banner()!.textContent).toContain('Hot');
  expect(document.title).toBe('(1) Test Site');
});

// docs/specs/devices-page.md, criterion 10.
describe('the navigation', () => {
  const current = () =>
    [...document.querySelectorAll('nav[aria-label="Main"] a[aria-current="page"]')].map((a) =>
      a.textContent!.trim(),
    );

  afterEach(() => {
    router.path = '/';
  });

  test('marks Devices current on the Devices page', () => {
    router.path = '/devices';
    render(App);
    expect(current()).toEqual(['Devices']);
  });

  test("marks nothing current on a device's page", () => {
    router.path = '/devices/0xdev';
    render(App);
    expect(current()).toEqual([]);
  });

  test('comes before the page content, after the site name', () => {
    render(App);
    const nav = screen.getByRole('navigation', { name: 'Main' });
    const brand = screen.getByRole('link', { name: 'Test Site' });
    const main = document.querySelector('main')!;
    expect(brand.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(nav.compareDocumentPosition(main) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByRole('banner').contains(nav)).toBe(true);
  });
});

// docs/specs/transports.md, criterion 36: one banner per disconnected or offline transport.
describe('the transport banners', () => {
  const banners = () =>
    [...document.querySelectorAll('div.banner[role="status"]')].map((b) =>
      b.textContent!.replace(/\s+/g, ' ').trim(),
    );

  test('none while every transport is connected and its network online', () => {
    app.site!.transports = [
      transportEntry({ upstream: 'online' }),
      transportEntry({ kind: 'other', title: 'Other' }),
    ];
    render(App);
    expect(banners()).toEqual([]);
  });

  test('names each disconnected transport, and each offline one that is connected', () => {
    app.site!.transports = [
      transportEntry({ kind: 'a', title: 'Alpha', connected: false, upstream: 'offline' }),
      transportEntry({ kind: 'b', title: 'Beta', upstream: 'offline' }),
      transportEntry({ kind: 'c', title: 'Gamma', connected: false }),
      transportEntry({ kind: 'd', title: 'Delta', upstream: 'online' }),
    ];
    render(App);
    expect(banners()).toEqual([
      'Alpha is disconnected. Showing the last known values.',
      'Beta is offline. Readings will resume when it reconnects.',
      'Gamma is disconnected. Showing the last known values.',
    ]);
  });

  test('none with no transport enabled', () => {
    app.site!.transports = [];
    render(App);
    expect(banners()).toEqual([]);
  });

  test('follow a transport event replacing the entry', () => {
    render(App);
    expect(banners()).toEqual([]);
    app.site!.transports[0] = transportEntry({ connected: false });
    flushSync();
    expect(banners()).toEqual(['Probe is disconnected. Showing the last known values.']);
  });
});
