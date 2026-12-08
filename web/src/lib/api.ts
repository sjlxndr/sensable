// SPDX-License-Identifier: Apache-2.0
/**
 * JSON API client.
 *
 * Behind the auth proxy, an expired session shows up as a 401 (we send Accept: JSON, so the
 * proxy answers 401 rather than redirecting) or as an opaque redirect to the IdP. Either way
 * the fix is a top-level navigation, which lets the proxy run the login flow.
 */

export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: string,
    public body?: unknown,
  ) {
    super(detail);
  }
}

export class SessionExpired extends Error {}

type Listener = () => void;
const expiredListeners = new Set<Listener>();
export const onSessionExpired = (fn: Listener) => {
  expiredListeners.add(fn);
  return () => expiredListeners.delete(fn);
};

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  headers.set('Accept', 'application/json');
  if (init.body !== undefined) headers.set('Content-Type', 'application/json');
  // CSRF: the server requires this header on state-changing requests.
  if (init.method && init.method !== 'GET') headers.set('X-Requested-With', 'sensable');
  let res: Response;
  try {
    res = await fetch(`/api/v1${path}`, {
      ...init,
      headers,
      credentials: 'same-origin',
      redirect: 'manual',
    });
  } catch (e) {
    throw new ApiError(0, navigator.onLine ? 'network error' : 'offline', e);
  }
  if (res.type === 'opaqueredirect' || res.status === 401) {
    expiredListeners.forEach((fn) => fn());
    throw new SessionExpired('session expired');
  }
  if (res.status === 204) return undefined as T;
  const body = await res.json().catch(() => null);
  if (!res.ok) {
    const detail = (body && (body.detail || body.title)) || res.statusText;
    throw new ApiError(res.status, String(detail), body);
  }
  return body as T;
}

export const get = <T>(path: string) => api<T>(path);
export const send = <T>(
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE',
  path: string,
  body?: unknown,
) => api<T>(path, { method, body: body === undefined ? undefined : JSON.stringify(body) });

export function reauthenticate(): void {
  // Full navigation to the current page: the proxy redirects to the IdP and back.
  window.location.reload();
}
