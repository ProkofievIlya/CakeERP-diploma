import { afterEach, describe, expect, it } from 'vitest';
import { applyTheme, getTheme, setTheme } from './theme';

afterEach(() => setTheme('system'));

describe('theme', () => {
  it('stores an explicit choice on <html data-theme>', () => {
    setTheme('dark');
    expect(getTheme()).toBe('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
  });

  it('"system" removes the attribute so the OS setting applies', () => {
    setTheme('light');
    setTheme('system');
    expect(localStorage.getItem('cakeerp.theme')).toBeNull();
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });

  it('ignores garbage in storage', () => {
    localStorage.setItem('cakeerp.theme', 'neon');
    applyTheme();
    expect(getTheme()).toBe('system');
    expect(document.documentElement.dataset.theme).toBeUndefined();
  });
});
