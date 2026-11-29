// SPDX-License-Identifier: Apache-2.0
/** Minimal history-API router (the server returns index.html for unknown paths). */

class Router {
  path = $state(window.location.pathname);
  /** `#panel-heater`, or empty; a page with that target moves focus to it. */
  hash = $state(window.location.hash);

  constructor() {
    window.addEventListener('popstate', () => {
      this.path = window.location.pathname;
      this.hash = window.location.hash;
    });
    document.addEventListener('click', (e) => {
      const a = (e.target as Element | null)?.closest?.('a');
      if (
        !a ||
        a.target ||
        a.hasAttribute('download') ||
        e.defaultPrevented ||
        e.button !== 0 ||
        e.metaKey ||
        e.ctrlKey ||
        e.shiftKey ||
        e.altKey
      )
        return;
      const url = new URL(a.href);
      if (url.origin !== window.location.origin || url.pathname.startsWith('/api/')) return;
      // A link to a fragment of this page, such as the skip link, is the browser's to follow.
      if (
        url.hash &&
        url.pathname === window.location.pathname &&
        url.search === window.location.search
      )
        return;
      e.preventDefault();
      this.go(url.pathname + url.search + url.hash);
    });
  }

  go(to: string): void {
    const here = window.location.pathname + window.location.search + window.location.hash;
    if (to !== here) history.pushState({}, '', to);
    this.path = window.location.pathname;
    this.hash = window.location.hash;
    window.scrollTo(0, 0);
  }

  match(pattern: string): Record<string, string> | null {
    const p = pattern.split('/');
    const s = this.path.split('/');
    if (p.length !== s.length) return null;
    const params: Record<string, string> = {};
    for (let i = 0; i < p.length; i++) {
      const seg = p[i] ?? '';
      const val = s[i] ?? '';
      if (seg.startsWith(':')) params[seg.slice(1)] = decodeURIComponent(val);
      else if (seg !== val) return null;
    }
    return params;
  }
}

export const router = new Router();
