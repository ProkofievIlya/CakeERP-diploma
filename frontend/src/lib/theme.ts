import { useSyncExternalStore } from 'react';

/** Colour theme: an explicit choice, or "system" to follow the OS. Stored per browser. */
export type Theme = 'light' | 'dark' | 'system';

const KEY = 'cakeerp.theme';
const listeners = new Set<() => void>();

export function getTheme(): Theme {
  const v = localStorage.getItem(KEY);
  return v === 'light' || v === 'dark' ? v : 'system';
}

/** Puts the choice on <html data-theme>; without the attribute the CSS follows prefers-color-scheme. */
export function applyTheme(t: Theme = getTheme()): void {
  const root = document.documentElement;
  if (t === 'system') delete root.dataset.theme;
  else root.dataset.theme = t;
}

export function setTheme(t: Theme): void {
  if (t === 'system') localStorage.removeItem(KEY);
  else localStorage.setItem(KEY, t);
  applyTheme(t);
  listeners.forEach((l) => l());
}

export function useTheme(): Theme {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      // "system": re-render when the OS switches between light and dark
      const mq = window.matchMedia?.('(prefers-color-scheme: dark)');
      mq?.addEventListener?.('change', l);
      return () => {
        listeners.delete(l);
        mq?.removeEventListener?.('change', l);
      };
    },
    getTheme,
    () => 'system' as Theme,
  );
}
