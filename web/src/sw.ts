// SPDX-License-Identifier: Apache-2.0
/// <reference lib="webworker" />
/**
 * Service worker: precaches the app shell (so the installed PWA opens offline), never caches
 * API responses (they are per-user and behind auth), and shows Web Push notifications.
 */
import { cleanupOutdatedCaches, matchPrecache, precacheAndRoute } from 'workbox-precaching';
import { NavigationRoute, registerRoute } from 'workbox-routing';
import { notificationOptions, type PushMessage } from './lib/notification';

declare const self: ServiceWorkerGlobalScope;

cleanupOutdatedCaches();
// Navigations go to the network first so the auth proxy can redirect to the IdP when the
// session has expired (serving a cached shell would loop on the login check). Only when the
// network is unreachable do we fall back to the cached shell. Workbox answers with the first
// route that matches, and the precache route matches a navigation to / (as /index.html), so
// this route is registered before it.
registerRoute(
  new NavigationRoute(
    async ({ request }) => {
      try {
        return await fetch(request);
      } catch {
        return (await matchPrecache('/index.html')) ?? Response.error();
      }
    },
    { denylist: [/^\/api\//] },
  ),
);
precacheAndRoute(self.__WB_MANIFEST);

self.addEventListener('install', () => void self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));

self.addEventListener('push', (event) => {
  let msg: PushMessage = { title: 'Sensable', body: 'New alert' };
  try {
    msg = event.data?.json() ?? msg;
  } catch {
    msg.body = event.data?.text() ?? msg.body;
  }
  event.waitUntil(self.registration.showNotification(msg.title, notificationOptions(msg)));
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = new URL((event.notification.data?.url as string) ?? '/', self.location.origin).href;
  event.waitUntil(
    (async () => {
      const all = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
      for (const c of all) {
        if ('focus' in c) {
          await c.focus();
          if ('navigate' in c) await (c as WindowClient).navigate(url);
          return;
        }
      }
      await self.clients.openWindow(url);
    })(),
  );
});

// Browser rotated the subscription: the page re-registers it on next open (Settings).
self.addEventListener('pushsubscriptionchange', () => {});
