// SPDX-License-Identifier: Apache-2.0
import { expect, test } from 'vitest';
import { ICONS, MASKABLE_BOX, base64Of, fit } from './appIcons';

test('a square image fills a square box', () => {
  expect(fit(100, 100, 512, 1)).toEqual({ x: 0, y: 0, w: 512, h: 512 });
});

test('a wide image is centered with its proportions kept, leaving bands above and below', () => {
  expect(fit(200, 100, 512, 1)).toEqual({ x: 0, y: 128, w: 512, h: 256 });
});

test('a tall image leaves bands at the sides', () => {
  expect(fit(100, 400, 180, 1)).toEqual({ x: 67.5, y: 0, w: 45, h: 180 });
});

test("the maskable box's corners lie on the circle of 80% diameter", () => {
  const { x, y, w } = fit(100, 100, 512, MASKABLE_BOX);
  expect(Math.hypot(x - 256, y - 256)).toBeCloseTo(0.4 * 512, 6);
  expect(w / 512).toBeCloseTo(0.5657, 4);
});

test('the four icons, their sizes and which sit on the theme color', () => {
  expect(ICONS.map((i) => [i.name, i.size, i.filled, i.box])).toEqual([
    ['icon_192', 192, false, 1],
    ['icon_512', 512, false, 1],
    ['maskable_512', 512, true, MASKABLE_BOX],
    ['apple_180', 180, true, 1],
  ]);
});

test('the base64 of a data URL', () => {
  expect(base64Of('data:image/png;base64,iVBORw0K')).toBe('iVBORw0K');
});
