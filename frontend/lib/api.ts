import { loginHref, safeNext } from './session-path';

export const API = '/api/v1';
export const documentUrl = (id: string) => `${API}/documents/${encodeURIComponent(id)}`;
export const invoiceUrl = (id: string) => `${API}/invoices/${encodeURIComponent(id)}`;
export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

// Browser memory only. The session cookie itself is never available to JS.
let csrfToken: string | undefined;
// Explicit logout owns navigation until the old document unloads. A pending activity or
// data read may receive 401 after the server revokes the cookie but before that navigation.
let signingOut = false;
let expiryDuringSignOut = false;
function redirectExpiredSession() {
  if (typeof window !== 'undefined' && safeNext(window.location.pathname) === window.location.pathname)
    window.location.replace(loginHref(window.location.pathname + window.location.search));
}
function readToken(session: { csrf_token?: unknown } | null) {
  if (typeof session?.csrf_token !== 'string' || !session.csrf_token)
    throw new ApiError(502, 'Could not verify the workspace session. Please try again.');
  return session.csrf_token;
}
async function apiFetch(url: string, init?: RequestInit) {
  if (!url.startsWith(`${API}/`)) throw new Error('Expected a workspace API path.');
  try {
    return await fetch(url, {
      ...init,
      credentials: 'same-origin',
      mode: 'same-origin',
      redirect: 'error',
      cache: 'no-store',
    });
  } catch {
    throw new ApiError(0, 'The API could not be reached. Check the connection and try again.');
  }
}
export async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  const write = !['GET', 'HEAD', 'OPTIONS'].includes((init?.method ?? 'GET').toUpperCase());
  if (write) {
    // Rehydrate lazily on a cold or refreshed page. Never replay a failed write.
    csrfToken ??= readToken(await request(`${API}/session`));
    headers.set('X-CSRF-Token', csrfToken);
  }
  const res = await apiFetch(url, { ...init, headers });
  if (res.status === 401) {
    csrfToken = undefined;
    if (signingOut) expiryDuringSignOut = true;
    else redirectExpiredSession();
    throw new ApiError(401, 'Your session has ended. Sign in again.');
  }
  if (res.status === 403 && write) {
    csrfToken = undefined;
    throw new ApiError(403, 'The change was not authorized. Reload the page and try again.');
  }
  if (!res.ok) {
    const body = await res.json().catch(() => null);
    const detail = body?.detail;
    const message =
      typeof detail === 'string'
        ? detail
        : Array.isArray(detail)
          ? detail
              .map((x) => (typeof x?.msg === 'string' ? x.msg : ''))
              .filter(Boolean)
              .join('; ')
          : '';
    throw new ApiError(
      res.status,
      message || `The API returned ${res.status}. Try again or contact your operator.`,
    );
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}
export function sendJSON<T>(url: string, method: 'PATCH' | 'POST', body: unknown) {
  return request<T>(url, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}
export function messageOf(e: unknown) {
  return e instanceof Error ? e.message : 'The request failed. Please try again.';
}
export async function signIn(username: string, password: string) {
  csrfToken = undefined;
  const res = await apiFetch(`${API}/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-LedgerLens-Request': 'browser' },
    body: JSON.stringify({ username, password }),
  });
  if (res.status === 401) throw new ApiError(401, 'Incorrect username or password. Try again.');
  if (res.status === 429)
    throw new ApiError(429, 'Too many attempts. Wait a moment before trying again.');
  if (!res.ok)
    throw new ApiError(res.status, 'Could not sign in. Try again or contact your workspace operator.');
  csrfToken = readToken(await res.json().catch(() => null));
}
export async function signOut() {
  signingOut = true;
  expiryDuringSignOut = false;
  try {
    await request<void>(`${API}/auth/logout`, { method: 'POST' });
    csrfToken = undefined;
    expiryDuringSignOut = false;
  } catch (error) {
    const expired = expiryDuringSignOut;
    expiryDuringSignOut = false;
    signingOut = false;
    // A failed logout does not prove expiry. Act only if this or a concurrent request saw a 401.
    if (expired || (error instanceof ApiError && error.status === 401)) redirectExpiredSession();
    throw error;
  }
}
