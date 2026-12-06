// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// The home page's banner, the navigation badge and the tab title leave out an acknowledged
// alert (docs/specs/alerts-ack.md, Behavior 7).
import { render, screen } from '@testing-library/svelte';
import { flushSync } from 'svelte';
import { afterEach, beforeEach, expect, test, vi } from 'vitest';
// The theme follows the system's color scheme, read when the modules load.
vi.hoisted(() => {
  globalThis.matchMedia = () =>
    Object.assign(new EventTarget(), {
      matches: false,
      media: '(prefers-color-scheme: dark)',
    }) as unknown as MediaQueryList;
});

import App from './App.svelte';
import { app } from './lib/state.svelte';
import type { Alert, AlertAck, Site } from './lib/types';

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
  );
  app.site = {
    name: 'Test Site',
    locations: [],
    bridge: { state: 'online', mqtt_connected: true },
    branding: { description: 'x', theme_color: '#0f1416' },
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

test('past its until on the page clock, the alert counts again without a new fetch', () => {
  app.alerts = [alert('Hot', ack('2026-12-06T15:10:00Z'))];
  render(App);
  expect(banner()).toBeNull();
  app.now = Date.parse('2026-12-06T15:10:30Z');
  flushSync();
  expect(banner()!.textContent).toContain('Hot');
  expect(document.title).toBe('(1) Test Site');
});
