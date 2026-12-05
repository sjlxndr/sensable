// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
// docs/specs/user-prefs.md, rule 8
import { afterEach, beforeEach, describe, expect, test } from 'vitest';
import { app } from './state.svelte';
import { followTheme } from './theme';

const CSS = `
:root { --bg: #fff; }
@media (prefers-color-scheme: dark) { :root { --bg: #000; } }
@media (max-width: 600px) { :root { --pad: 4px; } }
`;
const KIND_CSS = '@media (prefers-color-scheme: dark) { :root { --chart-1: #5fd3a8; } }';

/** The media condition of every `@media` rule on the page, in order. */
const conditions = () =>
  [...document.styleSheets].flatMap((s) =>
    [...s.cssRules].filter((r) => r instanceof CSSMediaRule).map((r) => r.media.mediaText),
  );

beforeEach(() => {
  for (const css of [CSS, KIND_CSS]) {
    const el = document.createElement('style');
    el.textContent = css;
    document.head.append(el);
  }
});

afterEach(() => {
  followTheme('system');
  document.head.replaceChildren();
});

describe('a forced theme', () => {
  test('dark makes every dark block always apply, and reports dark to the browser', () => {
    followTheme('dark');
    expect(conditions()).toEqual(['all', '(max-width: 600px)', 'all']);
    expect(document.documentElement.style.colorScheme).toBe('dark');
  });

  test('light makes every dark block never apply, and reports light to the browser', () => {
    followTheme('light');
    expect(conditions()).toEqual(['not all', '(max-width: 600px)', 'not all']);
    expect(document.documentElement.style.colorScheme).toBe('light');
  });

  test('system puts each original condition back, after either forced theme', () => {
    followTheme('dark');
    followTheme('light');
    followTheme('system');
    expect(conditions()).toEqual([
      '(prefers-color-scheme: dark)',
      '(max-width: 600px)',
      '(prefers-color-scheme: dark)',
    ]);
    expect(document.documentElement.style.colorScheme).toBe('');
  });

  test('a change redraws the charts, and choosing the same theme again does not', () => {
    const before = app.scheme;
    followTheme('dark');
    expect(app.scheme).toBe(before + 1);
    followTheme('dark');
    expect(app.scheme).toBe(before + 1);
    followTheme('system');
    expect(app.scheme).toBe(before + 2);
  });
});
