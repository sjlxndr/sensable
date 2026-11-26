// SPDX-License-Identifier: Apache-2.0
/** Web Push opt-in (RFC 8030 / RFC 8292). Subscriptions are stored per user on the server. */
import { send } from './api';
import type { PushSubscription as ServerSub } from './types';

export type PushSupport =
  { ok: true } | { ok: false; reason: 'unsupported' | 'ios-not-installed' | 'insecure' | 'denied' };

export function isIOS(): boolean {
  return (
    /iPad|iPhone|iPod/.test(navigator.userAgent) ||
    (navigator.userAgent.includes('Mac') && 'ontouchend' in document)
  );
}

export function isStandalone(): boolean {
  return (
    window.matchMedia('(display-mode: standalone)').matches ||
    (navigator as Navigator & { standalone?: boolean }).standalone === true
  );
}

export function pushSupport(): PushSupport {
  if (!window.isSecureContext) return { ok: false, reason: 'insecure' };
  // iOS/iPadOS 16.4+ only offers Push to web apps added to the Home Screen.
  if (isIOS() && !isStandalone()) return { ok: false, reason: 'ios-not-installed' };
  if (!('serviceWorker' in navigator) || !('PushManager' in window) || !('Notification' in window))
    return { ok: false, reason: 'unsupported' };
  if (Notification.permission === 'denied') return { ok: false, reason: 'denied' };
  return { ok: true };
}

function keyBytes(b64url: string): Uint8Array<ArrayBuffer> {
  const pad = '='.repeat((4 - (b64url.length % 4)) % 4);
  const raw = atob((b64url + pad).replace(/-/g, '+').replace(/_/g, '/'));
  const out = new Uint8Array(new ArrayBuffer(raw.length));
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

export async function currentSubscription(): Promise<globalThis.PushSubscription | null> {
  const reg = await navigator.serviceWorker.getRegistration('/');
  return (await reg?.pushManager.getSubscription()) ?? null;
}

/** Must be called from a user gesture (required by Safari). */
export async function subscribe(vapidKey: string): Promise<ServerSub> {
  const perm = await Notification.requestPermission();
  if (perm !== 'granted') throw new Error('Notification permission was not granted');
  const reg = await navigator.serviceWorker.ready;
  let sub = await reg.pushManager.getSubscription();
  if (!sub) {
    sub = await reg.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: keyBytes(vapidKey),
    });
  }
  return send<ServerSub>('POST', '/me/push-subscriptions', sub.toJSON());
}

export async function unsubscribe(serverId: string | null): Promise<void> {
  const sub = await currentSubscription();
  await sub?.unsubscribe();
  if (serverId) await send('DELETE', `/me/push-subscriptions/${serverId}`);
}
