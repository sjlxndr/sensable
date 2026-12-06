// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/user-prefs.md, rule 6
import { fireEvent, render, screen } from '@testing-library/svelte';
import { afterEach, beforeEach, describe, expect, test, vi } from 'vitest';
import { app } from '../lib/state.svelte';
import type { Me, Prefs } from '../lib/types';
import TimeRange from './TimeRange.svelte';

const sent = vi.hoisted(() => [] as { method: string; path: string; body: unknown }[]);
const answer = vi.hoisted(() => ({ fail: false, hold: [] as (() => void)[] | null }));
vi.mock('../lib/api', async (actual) => {
  const real = await actual<typeof import('../lib/api')>();
  return {
    ...real,
    send: (method: string, path: string, body: unknown) => {
      sent.push({ method, path, body });
      if (answer.fail) return Promise.reject(new real.ApiError(503, 'database unavailable'));
      const patch = body as { display: Partial<Prefs['display']> };
      const prefs = app.me!.prefs;
      const reply = { ...prefs, display: { ...prefs.display, ...patch.display } };
      if (!answer.hold) return Promise.resolve(reply);
      return new Promise((done) => answer.hold!.push(() => done(reply)));
    },
  };
});

const prefs = (range_hours: number): Prefs => ({
  units: null,
  push: {
    enabled: true,
    min_severity: 'warning',
    resolved: true,
    muted_rules: ['stale'],
    muted_locations: [],
    sticky_critical: true,
  },
  display: { theme: 'system', clock: null, range_hours },
});

const pressed = () =>
  screen
    .getAllByRole('button')
    .filter((b) => b.getAttribute('aria-pressed') === 'true')
    .map((b) => b.getAttribute('aria-label'));

beforeEach(() => {
  sent.length = 0;
  answer.fail = false;
  answer.hold = null;
  app.me = { email: 'a@example.com', roles: ['viewer'], prefs: prefs(720) } as unknown as Me;
});

afterEach(() => {
  app.me = null;
});

describe('the time range', () => {
  test("starts at the user's saved range", () => {
    render(TimeRange);
    expect(pressed()).toEqual(['30 days']);
  });

  test('offers 6 hours first, then the longer ranges, short on the button and named in full', () => {
    render(TimeRange);
    const buttons = screen.getAllByRole('button');
    expect(buttons.map((b) => b.textContent!.trim())).toEqual([
      '6 h',
      '24 h',
      '7 d',
      '30 d',
      '1 y',
    ]);
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual([
      '6 hours',
      '24 hours',
      '7 days',
      '30 days',
      '1 year',
    ]);
  });

  test('saves 6 hours when picked', async () => {
    render(TimeRange);
    await fireEvent.click(screen.getByRole('button', { name: '6 hours' }));
    expect(sent).toEqual([
      { method: 'PATCH', path: '/me/preferences', body: { display: { range_hours: 6 } } },
    ]);
    expect(pressed()).toEqual(['6 hours']);
  });

  test('is 24 hours before the user has loaded', () => {
    app.me = null;
    expect(app.rangeHours).toBe(24);
  });

  test('saves the range picked, and nothing else', async () => {
    render(TimeRange);
    await fireEvent.click(screen.getByRole('button', { name: '7 days' }));
    expect(sent).toEqual([
      { method: 'PATCH', path: '/me/preferences', body: { display: { range_hours: 168 } } },
    ]);
    expect(pressed()).toEqual(['7 days']);
    expect(app.me!.prefs.display.range_hours).toBe(168);
    expect(app.me!.prefs.push.muted_rules).toEqual(['stale']);
  });

  test('keeps the range picked when the save fails, and says it was not saved', async () => {
    answer.fail = true;
    render(TimeRange);
    await fireEvent.click(screen.getByRole('button', { name: '1 year' }));
    await new Promise((done) => setTimeout(done));
    expect(pressed()).toEqual(['1 year']);
    expect(screen.getByRole('status').textContent).toBe('Range not saved: database unavailable');
  });

  test('keeps the last pick when an earlier save answers after it', async () => {
    answer.hold = [];
    render(TimeRange);
    await fireEvent.click(screen.getByRole('button', { name: '7 days' }));
    await fireEvent.click(screen.getByRole('button', { name: '1 year' }));
    const [first, second] = answer.hold;
    second!();
    await new Promise((done) => setTimeout(done));
    first!();
    await new Promise((done) => setTimeout(done));
    expect(pressed()).toEqual(['1 year']);
    expect(app.me!.prefs.display.range_hours).toBe(8760);
  });

  test('clears the message once a later save works', async () => {
    answer.fail = true;
    render(TimeRange);
    await fireEvent.click(screen.getByRole('button', { name: '1 year' }));
    await new Promise((done) => setTimeout(done));
    answer.fail = false;
    await fireEvent.click(screen.getByRole('button', { name: '24 hours' }));
    await new Promise((done) => setTimeout(done));
    expect(screen.getByRole('status').textContent).toBe('');
  });
});
