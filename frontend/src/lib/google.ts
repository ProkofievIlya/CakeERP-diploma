/**
 * Google Identity Services (the "Sign in with Google" button). The script is loaded only when the server has
 * GOOGLE_CLIENT_ID (GET /api/auth/options/), so without it nothing is fetched from Google. The button returns an
 * ID token that the backend checks and exchanges for CakeERP tokens (apps/core/google.py).
 */

import type { Schema } from '../api/types';

/** GET /api/auth/options/: the Google Client ID (null — no button) and the password reset form address. */
export type SignInOptions = Schema<'AuthOptions'>;

interface GoogleId {
  initialize(o: { client_id: string; callback: (r: { credential: string }) => void; ux_mode?: 'popup' }): void;
  renderButton(el: HTMLElement, o: Record<string, string | number>): void;
}

declare global {
  interface Window {
    google?: { accounts: { id: GoogleId } };
  }
}

const SCRIPT = 'https://accounts.google.com/gsi/client';
let loading: Promise<GoogleId> | null = null;

export function loadGoogle(): Promise<GoogleId> {
  if (window.google) return Promise.resolve(window.google.accounts.id);
  loading ??= new Promise<GoogleId>((resolve, reject) => {
    const s = document.createElement('script');
    s.src = SCRIPT;
    s.async = true;
    s.onload = () => (window.google ? resolve(window.google.accounts.id) : reject(new Error('Google')));
    s.onerror = () => {
      loading = null;
      reject(new Error('Google'));
    };
    document.head.appendChild(s);
  });
  return loading;
}

export async function fetchSignInOptions(): Promise<SignInOptions | null> {
  try {
    const r = await fetch('/api/auth/options/');
    return r.ok ? ((await r.json()) as SignInOptions) : null;
  } catch {
    return null;
  }
}
