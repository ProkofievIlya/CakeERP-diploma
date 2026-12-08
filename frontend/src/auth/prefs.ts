import { patch } from '../api/client';
import { setLang, storedLang, type Lang } from '../lib/i18n';
import { getTheme, setTheme, type Theme } from '../lib/theme';

/**
 * Interface language and theme live in the user's profile, so they follow the user to another computer.
 * The browser keeps a copy (instant start without a flash); the server copy is saved in the background.
 */
export function chooseTheme(theme: Theme): void {
  setTheme(theme);
  void patch('/me/', { theme }).catch(() => undefined);
}

export function chooseLang(language: Lang): void {
  setLang(language);
  void patch('/me/', { language }).catch(() => undefined);
}

/**
 * After sign-in: a choice saved in the profile wins over this browser's. A profile that still has the defaults
 * takes this browser's choice instead (so nobody loses the theme they picked before profiles existed).
 */
export function syncPrefs(me: { theme: Theme; language: Lang }): void {
  const custom = me.theme !== 'system' || me.language !== 'uk';
  if (custom) {
    if (me.theme !== getTheme()) setTheme(me.theme);
    if (me.language !== storedLang()) setLang(me.language);
    return;
  }
  const local = { theme: getTheme(), language: storedLang() };
  if (local.theme !== me.theme || local.language !== me.language) void patch('/me/', local).catch(() => undefined);
}
