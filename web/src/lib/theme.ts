// SPDX-License-Identifier: Apache-2.0
/**
 * The user's theme (docs/specs/user-prefs.md, rule 8). Every dark palette is written once, in
 * an `@media (prefers-color-scheme: dark)` block; a forced theme rewrites those blocks' media
 * conditions in the page's style sheets, to one that always or never matches.
 */
import { app } from './state.svelte';
import type { Theme } from './types';

const DARK = 'prefers-color-scheme: dark';
/** Each rewritten rule's own condition, to put back for `system`. */
const original = new WeakMap<CSSMediaRule, string>();
let current: Theme = 'system';

function* darkRules(): Generator<[CSSMediaRule, string]> {
  for (const sheet of document.styleSheets) {
    for (const rule of sheet.cssRules) {
      if (!(rule instanceof CSSMediaRule)) continue;
      const own = original.get(rule) ?? rule.media.mediaText;
      if (own.includes(DARK)) yield [rule, own];
    }
  }
}

/** Applies `theme` to the page, and redraws the charts when it changed. */
export function followTheme(theme: Theme): void {
  if (theme === current) return;
  current = theme;
  for (const [rule, own] of darkRules()) {
    original.set(rule, own);
    rule.media.mediaText = theme === 'system' ? own : theme === 'dark' ? 'all' : 'not all';
  }
  document.documentElement.style.colorScheme = theme === 'system' ? '' : theme;
  app.scheme++;
}
