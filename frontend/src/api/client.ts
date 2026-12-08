import i18n, { t } from '../lib/i18n';
/** fetch wrapper with JWT: access token in memory, refresh token in localStorage, one retry after refresh. */
let access: string | null = null;
const REFRESH_KEY = 'cakeerp.refresh';

export class ApiError extends Error {
  constructor(
    public status: number,
    public data: unknown,
  ) {
    super(errorMessage(status, data));
    this.generic = !serverMessage(data);
  }

  /** True when the message is our own fallback ("Помилка 400"), not a text the server sent. */
  readonly generic: boolean;

  /**
   * Field errors from DRF: {field: ["msg"]}. Errors of nested rows ({lines: [{qty: ["msg"]}, {}]} or
   * {lines: {"0": {...}}}) are flattened to "lines.0.qty", so a bad row is never reported as a bare "Error 400".
   */
  fieldErrors(): Record<string, string> {
    if (!this.data || typeof this.data !== 'object' || Array.isArray(this.data)) return {};
    const out: Record<string, string> = {};
    const walk = (path: string, v: unknown) => {
      if (Array.isArray(v) && v.every((x) => typeof x === 'string')) {
        if (v.length) out[path] = v.join(' ');
      } else if (v && typeof v === 'object') {
        for (const [k, inner] of Object.entries(v as Record<string, unknown>)) walk(`${path}.${k}`, inner);
      }
    };
    for (const [k, v] of Object.entries(this.data as Record<string, unknown>)) {
      if (k !== 'detail' && k !== 'non_field_errors' && k !== 'issues') walk(k, v);
    }
    return out;
  }
}

function serverMessage(data: unknown): string | null {
  if (data && typeof data === 'object') {
    const d = data as Record<string, unknown>;
    if (typeof d.detail === 'string') return d.detail;
    // FastAPI (label service) validation: {detail: [{loc, msg}]}
    if (Array.isArray(d.detail) && d.detail.length) {
      return d.detail
        .map((e) => (e && typeof e === 'object' ? String((e as { msg?: unknown }).msg ?? '') : ''))
        .join(' ');
    }
    if (Array.isArray(d.non_field_errors)) return d.non_field_errors.join(' ');
  }
  return null;
}

function errorMessage(status: number, data: unknown): string {
  const server = serverMessage(data);
  if (server) return server;
  if (status === 403) return t('Недостатньо прав');
  if (status === 404) return t('Не знайдено');
  if (status === 429) return t('Забагато запитів поспіль, зачекайте кілька секунд');
  if (status >= 500) return t('Помилка сервера, спробуйте пізніше');
  return t('Помилка {{status}}', { status });
}

/** Thrown when the server could not be reached to renew the session (deploy, 5xx, 429, network). */
class SessionUnavailable extends ApiError {
  constructor() {
    super(503, null);
  }
}

/**
 * Renews the access token (through `refresh`). Only a rejected refresh token (400/401) ends the session: a deploy, a 5xx,
 * a rate limit or a network error must not sign the user out, so the token stays and the call fails
 * with 503 (the query is retried later).
 */
let refreshing: Promise<boolean> | null = null;

/**
 * Several queries that start together (a page load, a new tab) share one refresh request: otherwise each of them
 * renews the token on its own and a dozen requests at once run into the rate limit (429).
 */
function refresh(): Promise<boolean> {
  refreshing ??= renew().finally(() => {
    refreshing = null;
  });
  return refreshing;
}

/**
 * Refresh tokens are single-use (the server rotates them), so tabs must not renew with the same token at once:
 * the Web Locks API serialises renewals across tabs, and a tab that waited reads the token its neighbour stored.
 */
function renew(): Promise<boolean> {
  const locks = typeof navigator !== 'undefined' ? navigator.locks : undefined;
  return locks ? locks.request('cakeerp.refresh', () => renewOnce(true)) : renewOnce(true);
}

async function renewOnce(retry: boolean): Promise<boolean> {
  const token = localStorage.getItem(REFRESH_KEY);
  if (!token) return false;
  let r: Response;
  try {
    r = await fetch('/api/auth/refresh/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept-Language': i18n.language },
      body: JSON.stringify({ refresh: token }),
    });
  } catch {
    throw new SessionUnavailable();
  }
  if (r.status === 400 || r.status === 401) {
    // another tab (without Web Locks) may have rotated the token meanwhile: try once with the new one
    const current = localStorage.getItem(REFRESH_KEY);
    if (retry && current && current !== token) return renewOnce(false);
    if (current === token) localStorage.removeItem(REFRESH_KEY);
    return false;
  }
  if (!r.ok) throw new SessionUnavailable();
  const data = await r.json().catch(() => null);
  if (!data?.access) throw new SessionUnavailable();
  access = data.access;
  if (data.refresh) localStorage.setItem(REFRESH_KEY, data.refresh);
  return true;
}

export async function api<T = unknown>(path: string, init: RequestInit = {}, retry = true): Promise<T> {
  if (!access && retry) await refresh();
  const r = await fetch(`/api${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      'Accept-Language': i18n.language,
      ...(access ? { Authorization: `Bearer ${access}` } : {}),
      ...init.headers,
    },
  });
  if (r.status === 401 && retry && (await refresh())) return api<T>(path, init, false);
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (!r.ok) throw new ApiError(r.status, data);
  return data as T;
}

export const post = <T>(path: string, body?: unknown) =>
  api<T>(path, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) });
export const patch = <T>(path: string, body: unknown) => api<T>(path, { method: 'PATCH', body: JSON.stringify(body) });
export const del = (path: string) => api<null>(path, { method: 'DELETE' });

/** Raw authorized request (files): no JSON content type, one retry after a token refresh. */
async function raw(path: string, init: RequestInit, retry = true, base = '/api'): Promise<Response> {
  if (!access && retry) await refresh();
  const r = await fetch(`${base}${path}`, {
    ...init,
    headers: {
      'Accept-Language': i18n.language,
      ...(access ? { Authorization: `Bearer ${access}` } : {}),
      ...init.headers,
    },
  });
  if (r.status === 401 && retry && (await refresh())) return raw(path, init, false, base);
  if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => null));
  return r;
}

/**
 * Another service behind the same sign-in (the label service at /labels-api): the same JWT,
 * the same refresh and error handling as `api`.
 */
export function service(base: string) {
  return {
    async json<T>(path: string, init: RequestInit = {}): Promise<T> {
      const headers =
        init.body instanceof FormData ? init.headers : { 'Content-Type': 'application/json', ...init.headers };
      const r = await raw(path, { ...init, headers }, true, base);
      return (r.status === 204 ? null : await r.json()) as T;
    },
    /** A file as an object URL (images with the JWT that an <img src> cannot send); revoke it after use. */
    async objectUrl(path: string): Promise<string> {
      return URL.createObjectURL(await (await raw(path, {}, true, base)).blob());
    },
    download: (path: string, fallback: string) => saveFile(raw(path, {}, true, base), fallback),
  };
}

/** multipart/form-data upload (the browser sets the boundary). */
export async function upload<T>(path: string, form: FormData): Promise<T> {
  return (await raw(path, { method: 'POST', body: form })).json() as Promise<T>;
}

/** Downloads a file and saves it under the name the server gives in Content-Disposition. */
export async function download(path: string, fallback: string): Promise<void> {
  return saveFile(raw(path, {}), fallback);
}

/** The file name from Content-Disposition: filename*=UTF-8'' (Ukrainian names) first, then filename="…". */
export function dispositionName(header: string | null, fallback: string): string {
  const value = header ?? '';
  const star = /filename\*=UTF-8''([^;]+)/i.exec(value)?.[1];
  if (star) {
    try {
      return decodeURIComponent(star);
    } catch {
      /* a broken encoding: fall back to the plain name */
    }
  }
  return /filename="([^"]+)"/.exec(value)?.[1] ?? fallback;
}

async function saveFile(response: Promise<Response>, fallback: string): Promise<void> {
  const r = await response;
  const name = dispositionName(r.headers.get('Content-Disposition'), fallback);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

/** Sign-in with a password; `otp` — the authenticator code for users with two-factor sign-in (400 {otp} asks for it). */
export async function login(username: string, password: string, otp?: string): Promise<void> {
  const r = await fetch('/api/auth/token/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Accept-Language': i18n.language },
    body: JSON.stringify(otp ? { username, password, otp } : { username, password }),
  });
  if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => null));
  const data = await r.json();
  access = data.access;
  localStorage.setItem(REFRESH_KEY, data.refresh);
}

/**
 * Tokens the server issued without a sign-in (after the own password change: every older token is revoked,
 * this session keeps working with the new pair). Nothing to store — nothing changes.
 */
export function keepSession(data: { access?: string; refresh?: string } | null | undefined): void {
  if (!data?.access || !data.refresh) return;
  access = data.access;
  localStorage.setItem(REFRESH_KEY, data.refresh);
}

/** Sign-in with Google: the ID token from Google Identity Services is exchanged for CakeERP tokens. */
export async function loginWithGoogle(credential: string): Promise<void> {
  const r = await fetch('/api/auth/google/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'Accept-Language': i18n.language },
    body: JSON.stringify({ credential }),
  });
  if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => null));
  const data = await r.json();
  access = data.access;
  localStorage.setItem(REFRESH_KEY, data.refresh);
}

/**
 * A current access token for a WebSocket (it cannot use the 401 → refresh → retry of `api`).
 * `fresh` drops the token in memory first: the server closed the socket because the token expired.
 */
export async function accessToken(fresh = false): Promise<string | null> {
  if (fresh) access = null;
  if (!access) await refresh();
  return access;
}

/** Signs out: the server blacklists the refresh token (best effort, survives the page unloading), then it is dropped. */
export function logout(): void {
  const token = localStorage.getItem(REFRESH_KEY);
  access = null;
  localStorage.removeItem(REFRESH_KEY);
  if (token)
    fetch('/api/auth/logout/', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh: token }),
      keepalive: true,
    }).catch(() => undefined);
}

/** Builds a query string, skipping empty values. */
export function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : '';
}
