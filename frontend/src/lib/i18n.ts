import i18n from 'i18next';
import { useTranslation } from 'react-i18next';
import { initReactI18next } from 'react-i18next';
import en from '../locales/en.json';

/**
 * Interface language. Ukrainian is the main language and the source text: keys are the Ukrainian strings
 * themselves, so a missing translation still shows correct Ukrainian. The choice is stored per browser.
 */
export const LANGS = { uk: 'Українська', en: 'English' } as const;
export type Lang = keyof typeof LANGS;
const KEY = 'cakeerp.lang';

export function storedLang(): Lang {
  const v = typeof localStorage === 'undefined' ? null : localStorage.getItem(KEY);
  return v === 'en' ? 'en' : 'uk';
}

void i18n.use(initReactI18next).init({
  lng: storedLang(),
  fallbackLng: 'uk',
  resources: { uk: { translation: {} }, en: { translation: en } },
  keySeparator: false,
  nsSeparator: false,
  returnEmptyString: false,
  interpolation: { escapeValue: false },
  initAsync: false,
});
if (typeof document !== 'undefined') document.documentElement.lang = i18n.language;

export function setLang(l: Lang): void {
  localStorage.setItem(KEY, l);
  document.documentElement.lang = l;
  void i18n.changeLanguage(l);
}

/**
 * Translate a Ukrainian source string into the current language. Plain function, usable outside components:
 * the app re-mounts its tree when the language changes, so every render picks up the new language.
 */
export const t = (key: string, opts?: Record<string, unknown>): string => i18n.t(key, { ...opts }) as string;

/** Current language; re-renders the caller when it changes. */
export function useLang(): Lang {
  const { i18n: inst } = useTranslation();
  return inst.language === 'en' ? 'en' : 'uk';
}

/** Locale for numbers and dates in the current language. */
export const locale = () => (i18n.language === 'en' ? 'en-GB' : 'uk-UA');

export default i18n;
