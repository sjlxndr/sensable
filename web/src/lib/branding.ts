// SPDX-License-Identifier: Apache-2.0
import type { Branding } from './types';

/**
 * Sets the page's `description` and `theme-color` meta tags. Attribute values only, so a
 * description holding markup stays text (docs/specs/site-settings.md, Threat model).
 */
export function applyBranding(doc: Document, branding: Branding): void {
  doc.head.querySelector('meta[name="description"]')!.setAttribute('content', branding.description);
  doc.head.querySelector('meta[name="theme-color"]')!.setAttribute('content', branding.theme_color);
}
