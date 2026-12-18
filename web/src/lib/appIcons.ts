// SPDX-License-Identifier: Apache-2.0
/**
 * The app icons an admin sets, drawn in the browser from one picked image
 * (docs/specs/app-icons.md, Behavior 2).
 */

export type IconName = 'icon_192' | 'icon_512' | 'maskable_512' | 'apple_180';

export interface IconSpec {
  name: IconName;
  size: number;
  /** On the theme color, or transparent. */
  filled: boolean;
  /** The side of the centered box the image is drawn into, as a share of the icon's side. */
  box: number;
  label: string;
}

/** The maskable icon's box: its corners lie on the circle of 80% diameter Android may crop to. */
export const MASKABLE_BOX = 0.8 / Math.SQRT2;

export const ICONS: IconSpec[] = [
  { name: 'icon_192', size: 192, filled: false, box: 1, label: 'App icon, 192 by 192 pixels' },
  { name: 'icon_512', size: 512, filled: false, box: 1, label: 'App icon, 512 by 512 pixels' },
  {
    name: 'maskable_512',
    size: 512,
    filled: true,
    box: MASKABLE_BOX,
    label: 'Maskable app icon, 512 by 512 pixels',
  },
  {
    name: 'apple_180',
    size: 180,
    filled: true,
    box: 1,
    label: 'Apple touch icon, 180 by 180 pixels',
  },
];

/** Where an image of `width` by `height` goes in a square of `size`: whole, centered, its
 * proportions kept, inside a centered box of `box` times the side. */
export function fit(
  width: number,
  height: number,
  size: number,
  box: number,
): { x: number; y: number; w: number; h: number } {
  const side = size * box;
  const scale = side / Math.max(width, height);
  const w = width * scale;
  const h = height * scale;
  return { x: (size - w) / 2, y: (size - h) / 2, w, h };
}

/** Each icon as a PNG `data:` URL; the page's CSP allows `data:` images and refuses `blob:`. */
export function drawIcons(
  image: CanvasImageSource & { width: number; height: number },
  themeColor: string,
  doc: Document = document,
): Record<IconName, string> {
  const out = {} as Record<IconName, string>;
  for (const icon of ICONS) {
    const canvas = doc.createElement('canvas');
    canvas.width = canvas.height = icon.size;
    const ctx = canvas.getContext('2d')!;
    if (icon.filled) {
      ctx.fillStyle = themeColor;
      ctx.fillRect(0, 0, icon.size, icon.size);
    }
    const { x, y, w, h } = fit(image.width, image.height, icon.size, icon.box);
    ctx.imageSmoothingQuality = 'high';
    ctx.drawImage(image, x, y, w, h);
    out[icon.name] = canvas.toDataURL('image/png');
  }
  return out;
}

/** The base64 of a `data:` URL. */
export const base64Of = (dataUrl: string): string => dataUrl.slice(dataUrl.indexOf(',') + 1);
