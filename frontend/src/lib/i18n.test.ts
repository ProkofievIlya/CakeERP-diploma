import { afterEach, describe, expect, it } from 'vitest';
import en from '../locales/en.json';
import i18n, { locale, setLang, t } from './i18n';
import { money } from './format';

// every source file except tests, as text
const sources = import.meta.glob(['../**/*.{ts,tsx}', '!../**/*.test.{ts,tsx}'], {
  query: '?raw',
  import: 'default',
  eager: true,
}) as Record<string, string>;

const CYRILLIC = /[Ѐ-ӿ]/;
const LITERAL = /'((?:[^'\\\n]|\\.)*)'|"((?:[^"\\\n]|\\.)*)"/g;
// names of the languages themselves stay as they are
const SELF_NAMES = new Set(['Українська']);
const placeholders = (s: string) => (s.match(/\{\{\w+\}\}/g) ?? []).sort().join();

describe('English translation', () => {
  afterEach(() => setLang('uk'));

  it('covers every Ukrainian string of the interface', () => {
    const dict = en as Record<string, string>;
    const missing: string[] = [];
    for (const [file, text] of Object.entries(sources)) {
      const code = text.replace(/\/\*[\s\S]*?\*\/|^\s*\/\/.*$/gm, '');
      for (const m of code.matchAll(LITERAL)) {
        const s = (m[1] ?? m[2]).replace(/\\'/g, "'");
        if (CYRILLIC.test(s) && !(s in dict) && !SELF_NAMES.has(s)) missing.push(`${file}: ${s}`);
      }
    }
    expect(missing).toEqual([]);
  });

  it('keeps the placeholders of every string', () => {
    const broken = Object.entries(en as Record<string, string>).filter(
      ([k, v]) => !v || placeholders(k) !== placeholders(v),
    );
    expect(broken).toEqual([]);
  });

  it('switches language, locale and the html lang attribute', () => {
    expect(t('Зберегти')).toBe('Зберегти');
    setLang('en');
    expect(i18n.language).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    expect(localStorage.getItem('cakeerp.lang')).toBe('en');
    expect(t('Зберегти')).toBe('Save');
    expect(t('зауважень: {{n}}', { n: 3 })).toBe('issues: 3');
    expect(t('Склад', { context: 'recipe' })).toBe('Composition');
    expect(locale()).toBe('en-GB');
    expect(money('1234.5').replace(/\s/g, ' ')).toBe('1,234.50 ₴');
    setLang('uk');
    expect(t('Склад', { context: 'recipe' })).toBe('Склад');
    expect(locale()).toBe('uk-UA');
  });
});
