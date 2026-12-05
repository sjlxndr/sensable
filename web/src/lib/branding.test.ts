// SPDX-License-Identifier: Apache-2.0
// @vitest-environment jsdom
import { beforeEach, expect, test } from 'vitest';
import { applyBranding } from './branding';

const meta = (name: string) =>
  document.head.querySelector<HTMLMetaElement>(`meta[name="${name}"]`)!;

beforeEach(() => {
  document.head.replaceChildren(
    ...[
      ['theme-color', '#0f1416'],
      ['description', 'Zigbee sensor monitoring and alerts'],
    ].map(([name, content]) => Object.assign(document.createElement('meta'), { name, content })),
  );
});

test('sets the description and theme color meta tags', () => {
  applyBranding(document, { description: 'Greenhouse watch', theme_color: '#224466' });
  expect(meta('description').content).toBe('Greenhouse watch');
  expect(meta('theme-color').content).toBe('#224466');
});

test('a description holding markup is the attribute text, and adds no element', () => {
  const text = '<b>bold</b><script>alert(1)</script>"quoted"';
  applyBranding(document, { description: text, theme_color: '#224466' });
  expect(meta('description').content).toBe(text);
  expect(document.head.querySelectorAll('b, script')).toHaveLength(0);
  expect(document.head.children).toHaveLength(2);
});
