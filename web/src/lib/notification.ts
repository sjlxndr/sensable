// SPDX-License-Identifier: Apache-2.0

/** A Web Push message as the server sends it (`render` and `Notifier.on_alert` in push.py). */
export interface PushMessage {
  title: string;
  body?: string;
  tag?: string;
  url?: string;
  severity?: string;
  kind?: string;
  /** The user keeps critical alerts on screen (docs/specs/user-prefs.md, rule 5). */
  require_interaction?: boolean;
}

export function notificationOptions(msg: PushMessage): NotificationOptions {
  return {
    body: msg.body,
    tag: msg.tag, // a newer notification for the same alert replaces the old one
    icon: '/icons/icon-192.png',
    badge: '/icons/badge-72.png',
    data: { url: msg.url ?? '/' },
    requireInteraction: msg.require_interaction === true,
  };
}
